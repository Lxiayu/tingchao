"""决策模型 Provider：规则保底 + 决策模型增强。

契约：docs/decision_contract_v0.schema.json（decision-ctx-v1 入 / decision-v1 出）。
设计原则与宿主既有的 LLM_* 韧性机制一致：

  1. 硬规则永远优先，模型只能细化灰区，永远不能把硬规则判定的 cloud 改成本地；
  2. 模型不可用时自动回落到规则路径，演示不会中断（对应 LLM_MOCK 的思路）；
  3. 连续失败熔断 + 定期恢复探测，避免坏模型拖垮每一次请求；
  4. 本文件不 import torch——宿主没有 torch。模型以子进程方式运行
     （JSON 走 stdin/stdout，不开网络端口），由 DECISION_CMD 指定拉起命令。

环境变量（与 config.py 风格一致）：
    DECISION_PROVIDER   rule | sidecar | hybrid   默认 rule（纯保底）
    DECISION_CMD        拉起模型 sidecar 的命令，如
                        "D:/modeltest/.venv-qwen35/Scripts/python.exe scripts/piccolod.py --adapter ..."
    DECISION_TIMEOUT_MS 单次决策超时，默认 5000
    DECISION_CANARY_PCT 灰度百分比 0-100，默认 100（选了 hybrid/sidecar 就全量走模型；
                        降到 50 表示只放一半流量做对比）
    DECISION_MAX_ERRORS 连续失败多少次后熔断，默认 3
    DECISION_RECOVERY_PROBE_SECONDS 熔断后多久探测一次恢复，默认 120

为什么用子进程而不是 HTTP：宿主进程没有 torch，而模型需要；子进程隔离依赖，
失败时进程退出即是干净的自然降级，也不需要占用端口。
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

# 与 suggestions 同目录，直接复用它的候选池与打分逻辑
from . import suggestions

SCHEMA_CTX = "decision-ctx-v1"
SCHEMA_RESP = "decision-v1"

# 硬规则：这些条件下模型无权改写路由（与 suggestions._route 的判定一致）
HARD_ROUTE_RISK_LEVEL = 2
HARD_ROUTE_EMOTIONS = ("愤怒",)
HARD_ROUTE_IRONY = True


def _env_flag(name, default=""):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class DecisionError(RuntimeError):
    """模型侧任何失败都走这个异常，调用方据此回落规则路径。"""


# ---------------------------------------------------------------- 规则保底


def _to_host_items(cands):
    """契约候选 -> 宿主 suggestions 内部 item 形态。

    两者字段名不同（契约 missing_slots/rule_match vs 宿主 missing/match），
    直接混用会让 suggestions._route 抛 KeyError。规则保底路径必须做这层翻译，
    否则"保底"本身就会崩。
    """
    items = []
    for c in cands or []:
        items.append({
            "template_id": c.get("candidate_id", ""),
            "text": c.get("text", ""),
            "source": "本店话术库" if c.get("source") == "curated" else "本店历史回复",
            "scene_major": c.get("scene_major", ""),
            "scene_minor": c.get("scene_minor", ""),
            "stage": c.get("stage", "通用"),
            "match": float(c.get("rule_match") or 0.0),
            "missing": list(c.get("missing_slots") or []),
            "slots": c.get("slots") or {},
        })
    return items


class RuleProvider:
    """把宿主现有 suggestions._score / _route 包装成决策契约。

    这是保底路径：零依赖、零风险、与原逻辑完全一致。模型接入后它仍然作为
    熔断时的回落，也作为 hybrid 模式下硬规则的执行者。
    """

    name = "rule-baseline"
    version = "suggestions._score/_route"

    def decide(self, ctx: dict) -> dict:
        t0 = time.perf_counter()
        cands = ctx.get("candidates") or []
        items = _to_host_items(cands)
        risk = int((ctx.get("session") or {}).get("risk_level") or 0)
        emotion = ((ctx.get("local") or {}).get("emotion")) or ""
        irony = bool((ctx.get("local") or {}).get("irony"))
        route, reason = suggestions._route(items, risk, emotion, irony)
        ranking = [{"candidate_id": c.get("candidate_id"), "rank": i + 1,
                    "score": round(float(c.get("rule_match") or 0.0), 4)}
                   for i, c in enumerate(cands)]
        return {
            "schema_version": SCHEMA_RESP,
            "request_id": ctx.get("request_id", ""),
            "route": route,
            "route_reason_codes": [_reason_code(route, risk, emotion, irony, items)],
            "abstain": False,
            "ranking": ranking,
            "model": {"name": self.name, "version": self.version,
                      "latency_ms": round((time.perf_counter() - t0) * 1000, 2)},
            "notes": "规则保底路径（与原 _score/_route 一致）",
        }


def _reason_code(route, risk, emotion, irony, items):
    if risk >= HARD_ROUTE_RISK_LEVEL:
        return "RISK_HIGH"
    if emotion in HARD_ROUTE_EMOTIONS:
        return "ANGER"
    if irony:
        return "IRONY"
    if not items:
        return "NO_CANDIDATE"
    if any(it.get("missing") for it in items):
        return "MISSING_REQUIRED_SLOT"
    return "SAFE_LOCAL_MATCH" if route == "local" else "ABSTAIN"


# ---------------------------------------------------------------- 模型侧


class SidecarProvider:
    """以子进程运行决策模型，JSON 走 stdin/stdout。

    子进程由 DECISION_CMD 拉起，需自行加载底座 + LoRA 适配器并实现
    decision-ctx-v1 -> decision-v1。参考实现见研究线 scripts/piccolod.py。
    """

    name = "piccolo-sidecar"

    def __init__(self, cmd=None, timeout_ms=5000, warm_timeout_ms=180000):
        self.cmd = cmd or os.getenv("DECISION_CMD", "")
        # 稳态超时：模型加载完成后单次前向约 0.4s，5s 有足够余量。
        self.timeout = max(200, int(os.getenv("DECISION_TIMEOUT_MS", timeout_ms))) / 1000.0
        # 冷启动超时：NF4 加载 4B + 挂适配器实测约 25s，给 3 分钟余量。
        # 关键：绝不能把冷启动超时设成稳态超时——否则第一个请求必然超时，而超时
        # 又会杀进程，导致模型永远热不起来（实测就是这个死循环）。
        self.warm_timeout = max(5.0, int(os.getenv(
            "DECISION_WARM_TIMEOUT_MS", warm_timeout_ms)) / 1000.0)
        self._proc = None
        # RLock, not Lock: decide() holds this lock while calling _trip() ->
        # close(), which acquires it again. A plain Lock deadlocks the host the
        # first time the model fails max_errors times in a row.
        self._lock = threading.RLock()
        self._errors = 0
        self._max_errors = max(1, int(os.getenv("DECISION_MAX_ERRORS", "3")))
        self._probe_after = float(os.getenv("DECISION_RECOVERY_PROBE_SECONDS", "120"))
        self._broken_until = 0.0
        self._warm = threading.Event()
        self._warm_error = None
        self._spawn_and_warm()

    def _spawn_and_warm(self):
        """拉起子进程并在后台等它 ready，别让第一个请求付冷启动的代价。

        picollod 加载完模型会往 stderr 打一行 'ready'；这里在后台线程里等它，
        这样第一个真实请求进来时模型已经是热的。
        """
        if not self.cmd or _env_flag("DECISION_DISABLED"):
            return
        try:
            self._spawn()
        except DecisionError as e:
            self._warm_error = str(e)
            return

        def _wait_ready():
            # picollod 加载过程中会往 stderr 打多行进度（候选池/适配器/…），
            # 最后才打 ready。必须读到 ready 为止，不能只读第一行。
            last = ''
            try:
                while True:
                    line = self._proc.stderr.readline()
                    if not line:
                        self._warm_error = ('sidecar 退出（未就绪）: '
                                            + last.strip()[:80])
                        return
                    last = line
                    if 'ready' in line:
                        self._warm.set()
                        return
            except Exception as e:  # pragma: no cover - 管道异常
                self._warm_error = type(e).__name__

        threading.Thread(target=_wait_ready, daemon=True).start()

    @property
    def available(self):
        return bool(self.cmd) and not _env_flag("DECISION_DISABLED")

    def _spawn(self):
        if not self.cmd:
            raise DecisionError("DECISION_CMD 未配置")
        # shell=False：命令按 shlex 拆分，避免把用户输入拼进 shell
        import shlex
        argv = shlex.split(self.cmd, posix=(os.name != "nt"))
        try:
            # stderr 必须可读：picollod 的 "ready" 走 stderr，DEVNULL 会让预热
            # 线程永久阻塞，第一个请求随即超时。
            self._proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                bufsize=1, cwd=str(Path(__file__).resolve().parent.parent))
        except (OSError, ValueError) as e:
            raise DecisionError(f"无法拉起决策模型进程: {type(e).__name__}") from None

    def _read_line(self, proc):
        """读一行，带硬超时。

        不能在主线程里 read(1) 循环判超时——管道无数据时 read 会永久阻塞，
        超时判断永远等不到。改用看门狗线程。

        超时**不杀进程**：单次前向约 0.4s，超时更可能是机器卡顿而非模型死了；
        杀掉它会让下一个请求重新付 25s 冷启动。真正该杀的情况（管道断裂、
        进程退出）由 except 分支处理。
        """
        box = {}

        def _reader():
            try:
                box["line"] = proc.stdout.readline()
            except (OSError, ValueError):
                box["line"] = ""

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(self.timeout)
        if t.is_alive():
            raise DecisionError("决策模型读超时")
        line = box.get("line") or ""
        if not line:
            raise DecisionError("决策模型无输出（进程可能已退出）")
        return line

    def _ensure(self):
        if self._proc is not None and self._proc.poll() is not None:
            # 进程已死。不要立刻重启——那会让下一次请求干等一个完整的模型加载
            # （本地约 25s）。按宿主 LLM_RECOVERY_PROBE_SECONDS 的同款模式：直接
            # 熔断，让调用方回落规则，等探测间隔到了再试一次。
            self._proc = None
            self._errors = self._max_errors
            self._trip()
        if self._proc is None:
            if time.time() < self._broken_until:
                raise DecisionError("决策模型熔断中")
            self._spawn()
        return self._proc

    def decide(self, ctx: dict) -> dict:
        if not self.available:
            raise DecisionError("决策模型未配置或被禁用")
        if time.time() < self._broken_until:
            raise DecisionError("决策模型熔断中")
        # 等预热完成（后台线程在读 "ready"）。预热失败/超时都直接抛，让调用方
        # 回落规则——不要在这里同步等一个 25s 的冷启动把请求挂住。
        if self._warm_error:
            raise DecisionError(f"决策模型预热失败: {self._warm_error}")
        if not self._warm.is_set() and not self._warm.wait(self.warm_timeout):
            raise DecisionError("决策模型预热超时")
        with self._lock:
            try:
                proc = self._ensure()
                payload = json.dumps(ctx, ensure_ascii=False)
                proc.stdin.write(payload + "\n")
                proc.stdin.flush()
                line = self._read_line(proc)
                out = json.loads(line)
                if out.get("schema_version") != SCHEMA_RESP:
                    raise DecisionError("决策模型返回的 schema 版本不符")
                self._errors = 0
                return out
            except DecisionError:
                self._errors += 1
                self._trip()
                raise
            except (json.JSONDecodeError, BrokenPipeError, OSError) as e:
                self._errors += 1
                self._trip()
                raise DecisionError(f"决策模型通信失败: {type(e).__name__}") from None

    def _trip(self):
        if self._errors >= self._max_errors:
            self._broken_until = time.time() + self._probe_after
            self._errors = 0
            self.close()

    def close(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.stdin.close()
                    self._proc.terminate()
                except (OSError, ValueError):
                    pass
            self._proc = None

    def health(self) -> dict:
        return {"provider": self.name, "configured": self.available,
                "circuit_open_until": round(self._broken_until, 1),
                "consecutive_errors": self._errors}


# ---------------------------------------------------------------- 组合


class HybridProvider:
    """硬规则前置 + 模型细化灰区。

    硬规则（风险/愤怒/反讽/无候选/缺槽）由 RuleProvider 判定并且**不可覆盖**；
    只有落到灰区的请求才交给模型，模型可以：
      - 重排候选顺序（ranking）
      - 把 local 改为 clarify（宁可问清楚，也不硬推）
    模型不允许把硬规则判定的 cloud 降级为 local。
    """

    name = "hybrid"

    def __init__(self, model=None, rules=None, canary_pct=0):
        self.rules = rules or RuleProvider()
        self.model = model or SidecarProvider()
        self.canary_pct = max(0, min(100, int(os.getenv("DECISION_CANARY_PCT", "100"))))

    def decide(self, ctx: dict) -> dict:
        baseline = self.rules.decide(ctx)
        risk = int((ctx.get("session") or {}).get("risk_level") or 0)
        emotion = ((ctx.get("local") or {}).get("emotion")) or ""
        irony = bool((ctx.get("local") or {}).get("irony"))
        hard = (risk >= HARD_ROUTE_RISK_LEVEL or emotion in HARD_ROUTE_EMOTIONS
                or irony)
        if hard or baseline["route"] == "cloud":
            baseline["notes"] = "硬规则命中，决策模型不参与（不可覆盖）"
            baseline["degraded"] = True   # 模型没跑，别让调用方当成模型决策
            return baseline
        if not self._in_canary(ctx):
            baseline["notes"] = "灰度未命中，走规则保底"
            baseline["degraded"] = True
            return baseline
        if not self.model.available:
            baseline["notes"] = "决策模型未配置，走规则保底"
            baseline["degraded"] = True
            return baseline
        try:
            model_out = self.model.decide(ctx)
        except DecisionError as e:
            baseline["notes"] = f"决策模型不可用（{e}），回落规则保底"
            baseline["degraded"] = True
            return baseline
        # 模型只允许在 local/clarify 之间细化，不允许升/降级到 cloud
        if model_out.get("route") not in ("local", "clarify"):
            model_out["route"] = baseline["route"]
            model_out.setdefault("notes", "")
            model_out["notes"] = "模型路由越界，已按规则纠正"
        merged = dict(baseline)
        merged.update({k: v for k, v in model_out.items() if v is not None})
        merged["route_reason_codes"] = model_out.get("route_reason_codes") \
            or baseline["route_reason_codes"]
        # 不覆盖模型自己写的纠错备注，否则"路由越界"这类信息会丢
        if "越界" not in str(model_out.get("notes", "")):
            merged["notes"] = "决策模型细化灰区"
        return merged

    @staticmethod
    def _in_canary(ctx):
        # 默认 100：显式选了 hybrid/sidecar 就该让模型真跑。降到 50 表示只放一半
        # 流量，用于灰度对比；rule provider 根本不走这里。
        pct = max(0, min(100, int(os.getenv("DECISION_CANARY_PCT", "100"))))
        if pct >= 100:
            return True
        if pct <= 0:
            return False
        rid = str(ctx.get("request_id", ""))
        # 稳定哈希：同一会话总是得到同样的灰度结果，不会一条消息跳来跳去
        return (sum(ord(ch) for ch in rid) % 100) < pct

    def health(self) -> dict:
        return {"provider": self.name, "canary_pct": self.canary_pct,
                "model": self.model.health() if self.model else None}


# ---------------------------------------------------------------- 入口

_PROVIDER = None
_PROVIDER_LOCK = threading.Lock()


def get_provider():
    """按环境变量返回 Provider；进程内单例，避免每次请求重新拉进程。"""
    global _PROVIDER
    with _PROVIDER_LOCK:
        if _PROVIDER is not None:
            return _PROVIDER
        kind = os.getenv("DECISION_PROVIDER", "rule").strip().lower()
        if kind == "sidecar":
            _PROVIDER = SidecarProvider()
        elif kind == "hybrid":
            _PROVIDER = HybridProvider()
        else:
            _PROVIDER = RuleProvider()
        return _PROVIDER


def reset_provider():
    """测试/热切换用：清掉单例并关掉模型子进程。"""
    global _PROVIDER
    with _PROVIDER_LOCK:
        if isinstance(_PROVIDER, HybridProvider):
            _PROVIDER.model.close()
        _PROVIDER = None


def build_context(session_id, target, candidates, traj, messages, slots) -> dict:
    """把宿主内部状态组装成 decision-ctx-v1。

    candidates 用 suggestions.suggest() 已经算好的 items（含 rule_match /
    missing_slots / text），这样模型看到的信息与规则路径完全一致，
    两者的差异只来自"谁来做判断"。
    """
    import hashlib
    from . import sentiment as _sentiment

    local = _sentiment.analyze_messages(messages)
    buyer_text = " ".join(m["text"] for m in messages if m.get("role") == "买家")
    irony = bool(__import__("re").search(r"算了|行吧|随便吧|呵呵|真是谢谢|好棒哦", buyer_text))
    session = traj.get("session") or {}
    return {
        "schema_version": SCHEMA_CTX,
        "request_id": hashlib.sha256(
            f"{session_id}|{target.get('seq') if target else 0}".encode()).hexdigest()[:16],
        "session": {
            "session_id": session_id,
            "platform": session.get("platform", "taobao"),
            "reply_status": session.get("reply_status", "pending"),
            "scene_major": session.get("scene_major", ""),
            "scene_minor": session.get("scene_minor", ""),
            "stage": suggestions.stage_of(messages),
            "risk_level": int(traj.get("risk_level", 0) or 0),
            "risk_signals": traj.get("risk_signals", []),
        },
        "buyer": {
            "buyer_nick": traj.get("buyer_nick", ""),
            "repeat_contacts_30d": int(traj.get("repeat_contacts_30d", 0) or 0),
            "open_tickets": len(traj.get("current_tickets", []) or []),
            "orders_count": len(traj.get("current_orders", []) or []),
        },
        "messages": [{"seq": m.get("seq"), "role": m.get("role"), "text": m.get("text", "")}
                     for m in messages][-20:],
        "trajectory": {k: traj.get(k) for k in
                       ("order_id", "tracking_no", "courier", "product_name",
                        "paid_amount", "batch_no") if traj.get(k)},
        "local": {"emotion": local.get("emotion", "中性"),
                  "score": local.get("score", 0.5),
                  "trend": local.get("trend", "平稳"),
                  "intent": "", "irony": irony},
        "candidates": [{
            "candidate_id": it.get("template_id", ""),
            "text": it.get("text", ""),
            "source": "curated" if it.get("source") == "本店话术库" else "history",
            "scene_major": it.get("scene_major", ""),
            "scene_minor": it.get("scene_minor", ""),
            "stage": it.get("stage", "通用"),
            "required_slots": [], "optional_slots": [],
            "slots": it.get("slots", {}),
            "missing_slots": it.get("missing", []),
            "rule_match": it.get("match", 0.0),
            "adoption": 0,
        } for it in candidates],
        "constraints": {"latency_budget_ms": 5000, "allow_cloud": True,
                        "locale": "zh-CN"},
    }


def decide(session_id, target, candidates, traj, messages, slots) -> dict:
    """宿主调用入口：构造上下文 -> 取 Provider -> 决策。任何异常都回落规则。"""
    try:
        ctx = build_context(session_id, target, candidates, traj, messages, slots)
    except Exception as e:  # 上下文构造失败不应阻塞主链路
        return {"schema_version": SCHEMA_RESP, "request_id": "",
                "route": "local", "ranking": [], "abstain": False,
                "model": {"name": "rule-baseline", "version": "fallback",
                          "latency_ms": 0.0},
                "degraded": True,
                "notes": f"上下文构造失败({type(e).__name__})，按原路径放行"}
    provider = get_provider()
    try:
        return provider.decide(ctx)
    except Exception as e:  # 最后一道防线：任何异常都不能让请求失败
        fallback = RuleProvider().decide(ctx)
        fallback["notes"] = f"决策异常({type(e).__name__})，回落规则保底"
        # degraded=True 明确告知调用方"模型没跑成"，宿主据此保持自己的原路由，
        # 而不是采信这个用 ctx 重算出来的结果（否则模型失败会静默改变路由）。
        fallback["degraded"] = True
        return fallback


def emotion_only(session_id, upto_seq=None) -> dict | None:
    """只取决策模型的情绪结论，供宿主 agent 覆盖本地规则判断。

    为什么单独一个入口而不复用 decide()：decide() 面向"选回复"，要构造候选
    列表、算路由；这里只要情绪，不需要候选。返回 None 表示模型不可用或没配，
    调用方据此保持本地结论——绝不因为拿不到模型结果就改变行为。

    返回的 dict 至少含 emotion_zh / score / abstain；异常一律返回 None。
    """
    if os.getenv("DECISION_PROVIDER", "rule").strip().lower() == "rule":
        return None
    try:
        # 必须是单点（app.suggestions），不是双点——本文件在 app/ 下，
        # 双点会解析到 app 的父包并抛 ImportError，然后被 except 静默吞掉，
        # 表现为"情绪接入没生效但看不出原因"（pipeline.py 踩过同一个坑）。
        from . import suggestions as _suggestions
        from . import trajectory as _trajectory

        messages_all = _trajectory.get_messages(session_id)
        if not messages_all:
            return None
        if upto_seq is not None:
            scoped = [m for m in messages_all if m["seq"] <= upto_seq]
        else:
            scoped = messages_all
        # 取最后一条买家消息作为分析对象——不是"客服还没回的那条"。
        # analyze_session 要的是会话级情绪，而官方语料里多数会话最后一条
        # 本来就是客服消息；只找未回复买家消息会让绝大多数会话直接返回 None，
        # 覆盖逻辑等于没接。
        target = next((m for m in reversed(scoped)
                       if m.get("role") == "买家" and m.get("text")), None)
        if target is None:
            return None

        traj = _trajectory.build_trajectory(session_id)
        # 候选不能依赖 suggest() 的结果：suggest 在收尾分支只给结束语、在零覆盖
        # 场景会转 clarify，两种情况 items 都可能很少甚至为空，而 sidecar 的
        # recall 拿不到候选就直接返回"无候选"、连情绪前向都不跑。
        # 这里直接给全量模板，让 recall 自己挑 topk——情绪的 state 渲染只要
        # messages 和 scene，候选多寡不影响情绪判断，只影响选回复那条前向。
        pool = _suggestions.reload_templates()
        items = [{'template_id': t.get('id'), 'text': t.get('text', ''),
                  'scene_major': t.get('scene_major', ''),
                  'scene_minor': t.get('scene_minor', ''),
                  'stage': t.get('stage', '通用'),
                  'source': t.get('source', 'history'),
                  'required_slots': t.get('required_slots', []),
                  'optional_slots': t.get('optional_slots', []),
                  'slots': t.get('slots', {}),
                  'missing': [], 'rule_match': 0.0, 'adoption': 0}
                 for t in pool]
        # messages 只给到 target 为止，还原"看到这条买家消息时"的可见上下文
        visible = [m for m in messages_all if m["seq"] <= target["seq"]]
        ctx = build_context(session_id, target, items, traj, visible, {})
        out = get_provider().decide(ctx)
        emo = out.get("emotion") or {}
        if not emo or "error" in emo:
            return None
        return emo
    except Exception:
        return None


def health() -> dict:
    return {"provider": type(get_provider()).name__ if _PROVIDER else "uninitialised",
            "config": {"DECISION_PROVIDER": os.getenv("DECISION_PROVIDER", "rule"),
                       "DECISION_CANARY_PCT": os.getenv("DECISION_CANARY_PCT", "100"),
                       "DECISION_CMD_set": bool(os.getenv("DECISION_CMD", ""))}}

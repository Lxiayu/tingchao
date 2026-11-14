"""ETL 换数据集防呆测试：schema 校验 + 容错转换。"""
import openpyxl

from app import etl


def _mk_workbook(sheets: dict) -> openpyxl.Workbook:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, header in sheets.items():
        ws = wb.create_sheet(name)
        ws.append(header)
    return wb


def test_validate_schema_passes_on_real_xlsx():
    wb = openpyxl.load_workbook(etl.XLSX_PATH, read_only=True)
    assert etl.validate_schema(wb) == []


def test_validate_schema_catches_missing_sheet():
    sheets = {s: list(etl.REQUIRED_COLUMNS[s])
              for s in etl.REQUIRED_SHEETS if s != "订单"}
    wb = _mk_workbook(sheets)
    errs = etl.validate_schema(wb)
    assert any("订单" in e and "缺少工作表" in e for e in errs)


def test_validate_schema_catches_unknown_renamed_column():
    sheets = {s: list(etl.REQUIRED_COLUMNS[s]) for s in etl.REQUIRED_SHEETS}
    sheets["聊天记录"] = ["会话标识" if c == "会话ID" else c
                        for c in sheets["聊天记录"]]
    wb = _mk_workbook(sheets)
    errs = etl.validate_schema(wb)
    assert any("聊天记录" in e and "会话ID" in e for e in errs)


def test_validate_schema_accepts_known_alias():
    """常见别名（会话编号）应被归一化为标准列名并通过校验。"""
    sheets = {s: list(etl.REQUIRED_COLUMNS[s]) for s in etl.REQUIRED_SHEETS}
    sheets["聊天记录"] = ["会话编号" if c == "会话ID" else c
                        for c in sheets["聊天记录"]]
    wb = _mk_workbook(sheets)
    assert etl.validate_schema(wb) == []


def test_column_alias_mapping():
    assert etl._canon("会话编号") == "会话ID"
    assert etl._canon("消息内容") == "message_text"
    assert etl._canon("未知列") == "未知列"


def test_safe_converters_tolerate_dirty_values():
    assert etl._int("两件") == 0          # 非数字 → 默认值，不崩溃
    assert etl._int("2.0") == 2
    assert etl._int(None) == 0
    assert etl._float("¥1,299.50") == 1299.5
    assert etl._float("abc") == 0.0
    assert etl._float(None) == 0.0


def test_export_product_catalog_from_orders(tmp_path):
    import sqlite3
    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE orders(product_name TEXT, sku TEXT, qty INTEGER,"
                " unit_price REAL, gift TEXT)")
    con.execute("INSERT INTO orders VALUES ('新品精华30ml','SKU1',2,199.0,'小样A')")
    con.execute("INSERT INTO orders VALUES ('新品精华30ml','SKU1',1,199.0,'小样A')")
    p = etl.export_product_catalog(con, out_dir=tmp_path)
    con.close()
    assert p is not None and p.exists()
    text = p.read_text(encoding="utf-8")
    assert "新品精华30ml" in text and "SKU1" in text and "小样A" in text
    assert "自动生成" in text

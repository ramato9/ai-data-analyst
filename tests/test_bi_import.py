import zipfile

import pytest

from app.agent import describe_dataset
from app.workspace import DataError

TWB = """<workbook><datasources><datasource>
<column name='[sales]' caption='Sales'/><column name='[Calculation_1]' caption='Margin'><calculation class='tableau' formula='SUM([sales]) - SUM([cost])'/></column>
</datasource></datasources></workbook>"""


def hyper_file(path):
    from tableauhyperapi import (Connection, CreateMode, HyperProcess, Inserter, SqlType, TableDefinition, TableName,
                                 Telemetry)
    import datetime as dt
    table = TableDefinition(TableName("Extract", "Extract"), [
        TableDefinition.Column("city", SqlType.text()), TableDefinition.Column("day", SqlType.date()), TableDefinition.Column("sales", SqlType.double())])
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as h, \
            Connection(h.endpoint, str(path), CreateMode.CREATE_AND_REPLACE) as con:
        con.catalog.create_schema("Extract")
        con.catalog.create_table(table)
        with Inserter(con, table) as ins:
            ins.add_rows([["Rome", dt.date(2025, 1, 2), 1.5], ["Milan", dt.date(2025, 1, 3), 2.5]])
            ins.execute()


def test_tableau_workbook(empty, tmp_path):
    hyper_file(tmp_path / "Shops.hyper")
    book = tmp_path / "book.twbx"
    with zipfile.ZipFile(book, "w") as z:
        z.write(tmp_path / "Shops.hyper", "Data/Extracts/Shops.hyper")
        z.writestr("Data/shops.csv", "city\nRome\n")
        z.writestr("../../evil.csv", "a\n1\n")
        z.writestr("book.twb", TWB)
    assert empty.add_file(book, "book.twbx") == ["shops"]
    assert empty.query("SELECT city, day, sales FROM shops ORDER BY 1")["rows"] == [["Milan", "2025-01-03", 2.5], ["Rome", "2025-01-02", 1.5]]
    assert empty.meta["formulas"][0]["formula"] == "SUM([Sales]) - SUM([cost])"
    assert "Margin (Tableau field)" in describe_dataset(empty)
    empty.drop_table("shops")
    assert not empty.meta["formulas"]


def test_files_without_data_say_so(empty, tmp_path):
    p = tmp_path / "x.pbix"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Connections", "{}")
    for path, name, says in [(p, "x.pbix", "stored elsewhere"), (tmp_path / "x.twb", "x.twb", "packaged"), (tmp_path / "bad.pbix", "bad.pbix", "damaged")]:
        if not path.exists():
            path.write_bytes(b"nope")
        with pytest.raises(DataError, match=says):
            empty.add_file(path, name)
    assert not empty.tables

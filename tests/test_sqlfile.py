import pytest

from app import joins
from app.workspace import DataError

MYSQL = r"""-- MySQL dump 10.13
/*!40101 SET NAMES utf8 */;
CREATE TABLE `Customer` (`Id` int(11) NOT NULL AUTO_INCREMENT, `Name` varchar(50) DEFAULT 'x, (y)', `vip` tinyint(1), PRIMARY KEY (`Id`)) ENGINE=InnoDB;
CREATE TABLE `Sale` (`Id` int, `buyer` int DEFAULT NULL, `amt` decimal(10,2), `d` date, KEY `k` (`buyer`), CONSTRAINT `f` FOREIGN KEY (`buyer`) REFERENCES `Customer` (`Id`) ON DELETE SET NULL);
INSERT INTO `Customer` VALUES (1,'O\'Neil; Ltd',1),(2,'Ana -- B',0);
INSERT INTO `Sale` (`Id`,`buyer`,`amt`,`d`) VALUES (1,1,10.5,'2024-01-02'),(2,NULL,3,'2024-02-02'),(3,9,4,'2024-02-03');
"""
POSTGRES = r"""CREATE TABLE public.items (id integer NOT NULL, label character varying(40), ok boolean);
COPY public.items (id, label, ok) FROM stdin;
1	a\tb	t
2	\N	f
\.
CREATE FUNCTION f() RETURNS int AS $$ begin; insert into items values (9); end $$ LANGUAGE sql;
ALTER TABLE ONLY public.items
    ADD CONSTRAINT p PRIMARY KEY (id);
INSERT INTO public.items VALUES (3, 'C:\dir', true);
"""
SERVER = """CREATE TABLE [dbo].[Emp]([Id] [int] IDENTITY(1,1) NOT NULL, [Nm] [nvarchar](50) NULL, [Boss] [int], [At] [datetime])
GO
INSERT [dbo].[Emp] ([Id],[Nm],[Boss],[At]) VALUES (1, N'Zoë', NULL, CAST(N'2020-01-02T00:00:00.000' AS DateTime))
INSERT [dbo].[Emp] ([Id],[Nm],[Boss],[At]) VALUES (2, N'Bo', 1, CAST(N'2021-01-02T00:00:00.000' AS DateTime))
GO
"""


def load(ws, text, encoding="utf-8", newline="\n"):
    path = ws.folder / "dump.sql"
    path.write_text(text, encoding=encoding, newline=newline)
    return ws.add_file(path, "dump.sql")


def rows(ws, table):
    return ws.query(f"SELECT * FROM {table} ORDER BY 1")["rows"]


def test_mysql(empty):
    assert load(empty, MYSQL) == ["customer", "sale"]
    assert rows(empty, "customer") == [[1, "O'Neil; Ltd", True], [2, "Ana -- B", False]]
    assert rows(empty, "sale")[0] == [1, 1, 10.5, "2024-01-02"] and empty.tables["sale"]["columns"][1]["type"] == "BIGINT"
    k = joins.links(empty)[0]  # no name says that buyer is a customer, only the script does
    assert (k["table"], k["column"], k["to"], k["lost"]) == ("sale", "buyer", "customer", 1)


def test_postgres(empty):
    load(empty, POSTGRES)
    assert rows(empty, "items") == [[1, "a\tb", True], [2, None, False], [3, "C:\\dir", True]]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_sql_server(empty, newline):
    load(empty, SERVER, "utf-16", newline)
    assert rows(empty, "emp") == [[1, "Zoë", None, "2020-01-02"], [2, "Bo", 1, "2021-01-02"]] and not empty.tables["emp"]["partial"]


def test_only_rows_are_taken(empty):
    load(empty, "CREATE TABLE a (x int);\nINSERT INTO a VALUES (1);\nDROP TABLE a;\nDELETE FROM a;\nATTACH 'C:/x.db' AS y;\nINSERT INTO a VALUES (load_extension('x'));\nINSERT INTO a SELECT 5;")
    assert rows(empty, "a") == [[1]] and empty.tables["a"]["partial"]  # a row that could not be read is said, not hidden
    with pytest.raises(DataError, match="no rows"):
        load(empty, "SELECT * FROM a;")


def test_rows_without_a_table_definition(empty):
    load(empty, "INSERT INTO shop.a (x, y) VALUES (1, 'b'), (2, 'c') ON CONFLICT DO NOTHING;")
    assert rows(empty, "a") == [[1, "b"], [2, "c"]]


def test_an_unclosed_quote_ends_quickly(empty):
    with pytest.raises(DataError):
        load(empty, "INSERT INTO a VALUES ('" + "x\\" * 200_000)

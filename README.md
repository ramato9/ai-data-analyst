# AI Data Analyst

Upload a file or connect a database, ask a question in plain words, and get an answer with the SQL, Python and charts behind it. Click any underlined figure to see the step it came from.

![The automatic overview, a filter, an answer with its source, and a dashboard](docs/demo.gif)

*The answers are real, from the free local model (qwen3:8b). Each took one to two minutes on a computer without a graphics card.*

![The automatic overview](docs/overview.png)

![An answer with its chart](docs/answer.png)

![A dashboard of saved charts](docs/dashboard.png)

## What it can do

- **See an overview at once.** Headline numbers, trends, breakdowns and a daily calendar are built from the data in seconds, without a model. Click a bar or a slice to filter the page, or ask why something changed.
- **Get a full dashboard in one click.** Key numbers, a donut, histograms, bars, box plots, scatter, 100% bars, a heatmap, a radar profile, ratios and a top 10 are chosen to suit your data, without a model. Click any part, drag across a histogram, or use the filters, and every chart follows. Add and change charts with a live preview, or rebuild it around another number.
- **Make the dashboard yours.** Push or pull the edge of any chart to resize it: its neighbors make room as you go, and Ctrl+Z takes it back. Click Arrange to drag charts into place, or hide the ones you don't need, with undo. Colors and fonts sets the palette (or your own eight colors), the text and title fonts and the background, and any single chart can have its own color.
- **Take the dashboard with you.** Export it as a picture, PDF, web page, PowerPoint, Word, Excel, CSV, Power BI project or Tableau workbook, in your colors, fonts and layout. In Power BI and Tableau it stays a live report: click a bar and the other charts follow.
- **Ask in plain words.** The analyst writes the SQL or Python, runs it, and explains the result.
- **Join tables in every way.** Inner, left, right, full, semi, anti, cross, as-of, union and self joins. The app finds the matching columns, counts what each type would give on your data, and warns about unmatched or repeated rows before you join. Open any type to see exactly which rows meet, value by value, and search it by any name or ID. Type it in the chat or use Join tables, and keep the result as a new table. Clear commands like "left join orders with customers" run at once, without a model.
- **Manage queries by typing.** "Save that query as Top categories", "run Top categories", "rename it", "delete it", "bring it back". You can also ask for a cleaned or filtered copy of a table. Your original tables never change.
- **Get a complete analysis of a database.** One request covers every table: how they connect, missing and duplicate data, broken links between tables, far-off values, key numbers, what stands out, and charts. It takes a few seconds and needs no model.
- **Save charts from answers.** Pin any chart or query result under Saved. Swap in a newer file and everything updates.
- **Read** CSV, Excel, Parquet, JSON, SQL dumps (`.sql` from MySQL, PostgreSQL, SQL Server or SQLite), SQLite, DuckDB, Power BI (`.pbix`) and Tableau (`.twbx`, `.tdsx`, `.hyper`) files, or connect to PostgreSQL and MySQL.
- **Transform almost any file.** Drop in a PDF, a scan or photo of a table, a Word or PowerPoint file, a web page, nested JSON or XML, a log, an email or a ZIP. The tables inside are found and cleaned, every change is listed, and you can open the result as a dataset or download it as Excel, CSV, JSON or Parquet. No model is involved. Scans and photos use the text reader built into Windows.
- **Export** to PDF, Word, PowerPoint, a web page, Excel, CSV, images, Power BI (`.pbip`) and Tableau (`.twbx`). Charts in PowerPoint, Excel, Power BI and Tableau stay editable.
- **Share** by email or Teams chat, or post the summary in a Teams, Slack or Discord channel.

## Start

On Windows, double-click `start.bat`. The first start installs everything and takes a few minutes.

On macOS or Linux (Python 3.11 or newer):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run.py
```

Then pick a model in Settings, at the bottom left:

- **Claude** (best answers): paste an API key, or copy `.env.example` to `.env` and put it there. An `ant auth login` sign-in also works ([Anthropic CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)).
- **Ollama** (free and private): `ollama pull qwen3:8b`. Without a graphics card, expect a few minutes per question.

## Put it online

`python run.py --public --port 8772` starts the website version, so you can try it on your own computer first. It is made for strangers:

- Each visitor gets a private space, tied to a cookie, and it is deleted after 24 hours.
- The Python tool, database connections, PDF and Tableau export, channel posts, and Power BI, Tableau and DuckDB files are off. Each of them could be used to reach into the server.
- Visitors add their own Claude API key, or ask a few free questions a day if you set one. `ANALYST_VISITOR_QUESTIONS` (10) and `ANALYST_DAILY_QUESTIONS` (100, for everyone together) limit what that can cost you. Set a spending limit in the Claude Console as well.
- Files can be up to 15 MB. Reading photos and scans needs Windows, so it does not work on a Linux server.

To publish it on [Render](https://render.com): New, Blueprint, pick this repository. `render.yaml` and the `Dockerfile` do the rest. Leave `ANTHROPIC_API_KEY` empty if visitors should bring their own key.

## How it works

```
question -> agent (plans, picks tools) -> run_sql | join_tables | analyze_data | manage_queries | run_python | create_chart
               ^                                       |
               +---- looks at results, may go again ---+
                                  |
                     number check -> answer + charts
```

| File | What it does |
|---|---|
| `app/agent.py` | The agent loop, the prompt, and the re-check |
| `app/tools.py` | The tools, their input rules and limits |
| `app/commands.py` | Recognizes clear commands, so they run at once without a model |
| `app/joins.py` | Finds how tables link, counts every type of join, writes its SQL |
| `app/analysis.py` | The complete analysis of all tables |
| `app/sqlfile.py` | Reads the tables in a `.sql` file without running the file |
| `app/checks.py` | Looks up every figure of the answer in the tool results |
| `app/llm.py` | Claude (Anthropic SDK) and Ollama clients |
| `app/workspace.py` | Loads data into DuckDB, column profiles, read-only queries |
| `app/sandbox.py`, `app/py_harness.py` | Runs the model's Python in a separate, restricted process |
| `app/main.py` | Web API, with answers streamed as they are made |
| `app/public.py` | The website version: visitors, limits, and what is off |
| `app/transform.py` | Finds and cleans the tables in PDFs, pictures, documents and other files (`app/ocr.py` reads pictures) |
| `app/overview.py` | Builds the overview: picks the measures, links the tables, writes the queries |
| `app/studio.py` | The dashboard builder: picks charts, checks what the browser asks for, writes the queries |
| `app/studio_export.py` | Turns the built dashboard into Office, Power BI and Tableau files |
| `app/dashboard.py` | Saved cards, re-run on the current data |
| `app/exports.py`, `app/bi_export.py` | Office, PDF and data files; Power BI and Tableau files |
| `app/bi_import.py` | Reads tables and formulas out of Power BI and Tableau files |
| `app/share.py` | Posts a message to a channel webhook |
| `static/` | The interface: plain JavaScript and hand-drawn SVG charts, no build step (`look.js` holds the palettes, fonts and backgrounds) |

**The number check.** When the model finishes, each figure in its answer is looked up in what the tools returned. If some are missing, the model gets one chance to compute or correct them. Any that remain are marked with a wavy line. This catches invented and miscopied figures. It cannot tell whether the query itself was the right one, and a figure can match an unrelated result by chance.

## Limits to know about

- **The normal version is for your own computer only.** The Python tool blocks network access, other programs, and files outside its own folder, but it is not a hard security boundary. To let others in, use the website version above, which has no Python tool.
- With Claude, column names, sample values, query results and questions are sent to Anthropic. With Ollama, nothing leaves the computer unless you share it.
- Claude Opus 5.6 requires 30-day data retention, so it does not work for organizations with zero data retention.
- Databases are copied when you connect, up to 1 million rows and 60 tables. Connect again to refresh.
- **Power BI and Tableau files:** tables and formulas are read, not the report pages. A `.pbix` that only points to a dataset online has no data inside, so it cannot be read. After opening an exported Power BI project, click Refresh once. You can close the sign-in prompt.
- **Dashboards in Power BI and Tableau:** Power BI shows box plots as a table and the radar as bars. In Tableau, the radar, ratio and table charts don't follow clicks on the others. With more than 100,000 rows in view, both get each chart's results instead of the rows, so charts no longer filter each other.
- **Other tools** (Looker Studio, Qlik, Metabase and so on) have no file format to write, so use the Excel or CSV export there.
- **Sharing:** web links cannot carry a file, so for email and Teams chat the app saves the file and you attach it. Channel posts contain the message only.
- PDF export uses the Edge or Chrome on your computer.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests need no API key: the Claude client runs against a local stand-in.

## License

The Pokémon sample is public domain data from Kaggle ([source](app/demo/SOURCE.md)). Pokémon is a trademark of Nintendo, Creatures Inc. and GAME FREAK inc.; this project is not connected to them.

[MIT](LICENSE). The Instrument Sans font in `static/fonts` has its own [license](static/fonts/LICENSE).

# Colorado Construction Intelligence

Sales-focused public building-permit intelligence for **new single-family, multifamily, and commercial construction**.

## v0.1

- Aurora public Building Permits ArcGIS collector
- Pikes Peak regional issued detached homes, attached townhouses and duplex permits from exact project codes 101–103
- Arvada issued permits for detached new homes and new multifamily buildings
- permit normalization, qualification, scoring and persistent history
- source health: technical status, freshness, record-volume anomalies and cached-data reporting
- sortable/filterable browser dashboard
- builder/GC rollups
- RSS feeds: all new construction, single-family, multifamily, commercial and top opportunities
- GitHub Actions every six hours and automatically after code changes on `main`
- GitHub Pages deployment

Aurora’s official open-data layer exposes permit number, issue date, permit and building type, project description, valuation, and address. See `docs/SOURCE_DIRECTORY.md` for the broader Colorado rep-prospecting directory and next collectors.

The Pikes Peak Regional Building Department collector uses the free last-month and last-week issue reports. It confirms each printed issue date and reconciles detached, attached-townhouse and duplex permit IDs to their Code 101–103 subtotals. The issuing authority is Pikes Peak Regional Building Department. The address includes the jobsite locality as published. Attached housing keeps its reported permit scope, with dwelling units and current status left unknown. Report links rotate with their coverage windows, and older permits can be reopened by official permit number. [Monthly report](https://www.pprbd.org/File/Report?report=46) · [Weekly report](https://www.pprbd.org/File/Report?report=45) · [Official permit lookup](https://account.pprbd.org/PublicAccess/Permit_Details.aspx)

The [City of Arvada public permit search](https://permits.arvada.org/eTRAKiT3/Search/permit.aspx) publishes separate dates for applications, approvals, and issuance. Its CSV export is reconciled to the public search result total. Coverage is limited to the latest 14 days of detached new homes and new multifamily buildings with an official issue date and `ISSUED` or `FINALED` status. Look up each record by permit number.

## GitHub Pages

Set **Settings → Pages → Source → GitHub Actions**. The launch commit triggers the workflow automatically; you can also run it manually from Actions.

## Local run

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m colorado_permits.main
python -m http.server 8000 -d public
```

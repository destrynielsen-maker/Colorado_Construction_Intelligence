# Colorado Construction Intelligence

Sales-focused public building-permit intelligence for **new single-family, multifamily, and commercial construction**.

## v0.1

- Aurora public Building Permits ArcGIS collector
- Pikes Peak regional issued detached homes, attached townhouses and duplex permits from exact project codes 101–103
- Arvada issued permits for new detached and attached homes and multifamily buildings
- permit normalization, qualification, scoring and persistent history
- source health: technical status, freshness, record-volume anomalies and cached-data reporting
- sortable/filterable browser dashboard
- builder/GC rollups
- RSS feeds: all new construction, single-family, multifamily, commercial and top opportunities
- GitHub Actions every six hours and automatically after code changes on `main`
- GitHub Pages deployment

Aurora’s official open-data layer exposes permit number, issue date, permit and building type, project description, valuation, and address. See `docs/SOURCE_DIRECTORY.md` for the broader Colorado rep-prospecting directory and next collectors.

The Pikes Peak Regional Building Department collector uses the free last-month and last-week issue reports. It confirms each printed issue date and reconciles detached, attached-townhouse and duplex permit IDs to their Code 101–103 subtotals. The issuing authority is Pikes Peak Regional Building Department. The address includes the jobsite locality as published. Attached housing keeps its reported permit scope, with dwelling units and current status left unknown. Report links rotate with their coverage windows, and older permits can be reopened by official permit number. [Monthly report](https://www.pprbd.org/File/Report?report=46) · [Weekly report](https://www.pprbd.org/File/Report?report=45) · [Official permit lookup](https://account.pprbd.org/PublicAccess/Permit_Details.aspx)

The [City of Arvada public permit search](https://permits.arvada.org/eTRAKiT3/Search/permit.aspx) publishes applications, approvals and issue dates separately. The 14-day search covers new detached and attached homes and new multifamily buildings with an official issue date and issued or finaled status. Attached homes retain their individual permit numbers. Unit counts remain unknown because descriptions can refer to a shared building. If the City prints an incomplete total, the collector reconciles shorter date windows and withholds any incomplete day. Source health lists the gap and keeps the last complete refresh date. Prior records remain searchable.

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

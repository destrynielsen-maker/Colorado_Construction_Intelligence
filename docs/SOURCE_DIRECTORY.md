# Colorado Permit / Prospecting Sources

| Market | Direct source | Type | Use |
|---|---|---|---|
| Aurora | https://ags.auroragov.org/aurora/rest/services/OpenData/MapServer/44 | Public Building Permits ArcGIS layer | **Automated v0.1** |
| Aurora | https://www.auroragov.org/city_hall/maps/development_maps | Active development maps | Early-stage prospecting |
| Colorado Springs / El Paso County | https://www.pprbd.org/Information/Reports | Daily/weekly/monthly issued reports | **Highest-priority next adapter** |
| PPRBD | https://account.pprbd.org/PublicAccess/permits.aspx | Permit/address/nearby permit search | Rep research |
| Denver | [Residential Construction Permits GIS](https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/ArcGIS/rest/services/ODC_DEV_RESIDENTIALCONSTPERMIT_P/FeatureServer/316) | Official issued residential permits | Collects 90 days of detached one-family new buildings with sole statistical code 001, one reported unit, a required certificate of occupancy, and no cancellation or accessory scope shown in the evidence. Uses the city's published issue day, which the city records at permit fee payment. Coverage is limited to that scope. [Printed city permit and code definition, pp. 82–83](https://www.denvergov.org/files/assets/public/v/1/board-of-adjustment-zoning/documents/case-files/43-2026-2369-south-williams-street-exhibits.pdf#page=83) |
| Denver | https://aca-prod.accela.com/DENVER/Cap/CapHome.aspx?module=Development | Development and construction permit search | Individual rep research |
| Castle Rock | https://www.crgov.com/1896/Building-Reports | Issued permit database/reports | High-priority next adapter |
| Castle Rock | https://etrakitt9.crgov.com/ | Permit + project search | Rep research |
| Douglas County | https://services.arcgis.com/seTexOicoRXDvRsJ/arcgis/rest/services/All_Permits_View/FeatureServer/0 | Official nightly issued permit export | Collects custom and stock new homes and new apartment and townhouse permits issued by the county in unincorporated areas. The geographic scope follows the issuing authority. |
| Douglas County | https://apps.douglas.co.us/building/services/Default.aspx?PossePresentation=AdvancedPermitSearch | Advanced permit search/export | Permit details and manual research |
| Parker | https://www.parkerco.gov/474/Monthly-Building-Reports | Monthly building / SFD reports | Next adapter |
| Fort Collins | https://accela-aca-s.fcgov.com/CitizenAccess/Cap/CapHome.aspx?TabName=HOME&module=Building | Accela permit search | Rep research |
| Larimer County | https://onlineportal.larimer.org/EnerGov_Prod/selfservice/LarimerCOProd#/search | Public issue-date search | Collects County-issued new single-family homes and new primary commercial buildings with a verified issue date in the past 30 days. The official issuer determines coverage, independent of postal city. |
| Loveland | https://www.lovgov.org/services/development-services/building-division/policies-reports | Residential/commercial reports | Next adapter |
| City of Boulder | https://open-data.bouldercolorado.gov/datasets/e3ff6248e4a547bcba31025d2c5c9fee | City Construction Permits ArcGIS table | Last 90 days of City-issued principal detached homes, duplexes and explicit new four- and eight-plex multifamily buildings. Work descriptions and reported units must agree. Child permits, commercial and accessory buildings are outside scope. The displayed permit number is preserved. CSV keys and RSS GUIDs use the official PermitID, also in JSON raw.official_permit_id. Boulder County has its own permitting source. |
| Boulder | https://energovcss.bouldercolorado.gov/EnerGov_Prod/SelfService | EnerGov permits/plans | Rep research |
| Longmont | https://longmontcolorado.gov/building-inspection/permits/building-permit-reports/ | Permit reports | Next adapter |
| Greeley | https://trakit.greeleygov.com/etrakit/ | eTRAKiT permits/projects/map | Rep research |
| Weld County | https://www.weld.gov/Live-Work/Property/Permits-Records | Permits / land-use records | Rep research |
| Thornton | [City Building Permits GIS](https://maps.thorntonco.gov/citydevweb/rest/services/Permits/MapServer/1) | Official building issue-date rows | Collects City-issued detached homes, primary multifamily shells and selected commercial new construction with an exact issue date and explicit primary scope. A shell's multiple GIS addresses count once by its official permit number. Foundation-only work, unit child permits and accessory work are outside the tracked scope. The dashboard links to exact City report pages for 39 verified September through November 2026 matches, including 19 existing November records. The reports supplement evidence for those records. Issuer health continues to report the automated GIS collection and its freshness separately. [Official monthly reports](https://www.thorntonco.gov/business-development/city-development/building-permits-inspections) |
| Thornton | https://cityviewportal.thorntonco.gov/Permit/InspectionLocator | Permit search | Rep research |
| Westminster | https://www.westminsterco.gov/617/Apply-for-a-Permit-Project | Permit/project records | Rep research |
| Arvada | https://permits.arvada.org/eTRAKiT3/Search/permit.aspx | Public issued-date search and CSV export | Last 14 days of new detached and attached homes and multifamily buildings. Incomplete dates are withheld and reported in source health. Official details link to the individual permit. |
| Grand Junction | https://www.gjcity.org/562/Transparency-Portal | Permit/project search | Rep research |

## Strategy

Use planning/development trackers to find projects early; use issued building permits to confirm that construction is moving. PPRBD is especially valuable because it serves Colorado Springs plus surrounding El Paso County communities and exposes reports and project codes for new SFR, townhomes, duplexes, multifamily and commercial construction.

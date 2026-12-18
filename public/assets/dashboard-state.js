const thorntonReportFiles = {
  '2026-09': 'building-permit-report-september',
  '2026-10': 'building-permit-report-october-2026',
  '2026-11': 'building-permit-report-november-2026'
};

const thorntonReportedPermits = {
  PRRNEW202600453: ['2026-09-24', 111],
  PRRNEW202601543: ['2026-09-23', 112],
  PRRNEW202603926: ['2026-09-16', 115],
  PRRNEW202604239: ['2026-09-18', 116],
  PRRNEW202604240: ['2026-09-18', 116],
  PRRNEW202604246: ['2026-09-18', 116],
  PRRNEW202604247: ['2026-09-18', 116],
  PRRNEW202604465: ['2026-09-16', 118],
  PRRNEW202604466: ['2026-09-24', 118],
  PRCNEW202601028: ['2026-10-05', 4],
  PRCNEW202601049: ['2026-10-21', 4],
  PRCNEW202601050: ['2026-10-22', 4],
  PRRNEW202604251: ['2026-10-16', 98],
  PRRNEW202604400: ['2026-10-02', 98],
  PRRNEW202604416: ['2026-10-29', 98],
  PRRNEW202604974: ['2026-10-07', 99],
  PRRNEW202604986: ['2026-10-07', 99],
  PRRNEW202605075: ['2026-10-29', 99],
  PRRNEW202605129: ['2026-10-22', 100],
  PRRNEW202605134: ['2026-10-15', 100],
  PRRNEW202601497: ['2026-11-25', 83],
  PRRNEW202601500: ['2026-11-10', 83],
  PRRNEW202603927: ['2026-11-04', 84],
  PRRNEW202604160: ['2026-11-19', 84],
  PRRNEW202604249: ['2026-11-04', 84],
  PRRNEW202604250: ['2026-11-04', 84],
  PRRNEW202604252: ['2026-11-10', 85],
  PRRNEW202604902: ['2026-11-19', 87],
  PRRNEW202605045: ['2026-11-04', 87],
  PRRNEW202605093: ['2026-11-19', 87],
  PRRNEW202605131: ['2026-11-19', 88],
  PRRNEW202605236: ['2026-11-03', 90],
  PRRNEW202605295: ['2026-11-03', 91],
  PRRNEW202605543: ['2026-11-19', 91],
  PRRNEW202605562: ['2026-11-23', 91],
  PRRNEW202605563: ['2026-11-23', 91],
  PRRNEW202605564: ['2026-11-23', 92],
  PRRNEW202605568: ['2026-11-30', 92],
  PRRNEW202605570: ['2026-11-10', 92]
};

window.PermitDashboardConfig = Object.freeze({
  filename: 'colorado-construction-matching.csv',
  showConfidence: true,
  identity(permit) {
    return permit.jurisdiction === 'Boulder' ? permit.raw?.official_permit_id : null;
  },
  evidence(url, permit) {
    if (url.protocol !== 'https:' || url.username || url.password || url.port) return '';
    const route = url.pathname.toLowerCase();
    if (permit.state === 'CO' && permit.jurisdiction === 'Aurora' &&
        permit.source_name === 'Aurora Building Permits Open Data' &&
        url.hostname === 'ags.auroragov.org' && route === '/aurora/rest/services/opendata/mapserver/44' &&
        !url.search && !url.hash && /^\d{2}-\d{1,7}-\d{3}-\d{2}$/.test(permit.permit_number) &&
        String(permit.raw?.Permit_ || '').trim() === permit.permit_number) {
      const record = new URL(url.href);
      record.pathname += '/query';
      record.search = new URLSearchParams({
        where: "Permit_ = '" + permit.permit_number + "'",
        outFields: 'Permit_,IssueDate,FolderDesc,FolderGroupDesc,SubDesc,FolderDescription,valuation,Address',
        returnGeometry: 'false', f: 'pjson'
      }).toString();
      return record.href;
    }
    if (permit?.jurisdiction === 'Pikes Peak Regional Building Department' &&
        /^[A-Z0-9]{5,12}$/.test(permit.permit_number) &&
        url.protocol === 'https:' && !url.port && !url.username && !url.password && !url.hash &&
        url.hostname === 'www.pprbd.org' && route === '/file/report' &&
        url.searchParams.size === 1 && ['45', '46'].includes(url.searchParams.get('report'))) {
      const detail = new URL('https://account.pprbd.org/PublicAccess/Permit_Details.aspx');
      detail.searchParams.set('Permit', permit.permit_number);
      return detail.href;
    }
    if (permit.jurisdiction === 'Fort Collins' && url.hostname === 'accela-aca.fcgov.com' &&
        route === '/citizenaccess/cap/capdetail.aspx' && !url.hash &&
        url.searchParams.get('agencyCode') === 'FTCOLLINS' &&
        ['capID1', 'capID2', 'capID3'].every(key => url.searchParams.getAll(key).length === 1 && url.searchParams.get(key))) return url.href;
    if (permit.jurisdiction === 'Larimer County' && url.hostname === 'onlineportal.larimer.org' &&
        route === '/energov_prod/selfservice/larimercoprod' && !url.search &&
        /^#\/permit\/[a-f0-9-]{36}$/i.test(url.hash)) return url.href;
    if (permit?.jurisdiction === 'Denver' && /^20\d{2}-RESCON-\d{7}$/.test(permit.permit_number) &&
        url.hostname === 'services1.arcgis.com' &&
        route === '/zdb7qr0btyrg0xpl/arcgis/rest/services/odc_dev_residentialconstpermit_p/featureserver/316/query' &&
        url.searchParams.get('where') === `PERMIT_NUM = '${permit.permit_number}'` &&
        url.searchParams.get('f') === 'html') return url.href;
    if (permit?.jurisdiction === 'Thornton' && /^PR[RC]NEW20\d{7}$/.test(permit.permit_number) &&
        url.hostname === 'maps.thorntonco.gov' && route === '/citydevweb/rest/services/permits/mapserver/1/query' &&
        url.searchParams.get('where') === `PermitNumber = '${permit.permit_number}'` &&
        url.searchParams.get('f') === 'html') {
      const reported = thorntonReportedPermits[permit.permit_number];
      if (reported?.[0] === permit.issued_date) {
        const [issued, page] = reported;
        return `https://www.thorntonco.gov/media/file/${thorntonReportFiles[issued.slice(0, 7)]}#page=${page}`;
      }
      return url.href;
    }
    if (permit?.jurisdiction === 'Pueblo and Boone' && /^\d{7}$/.test(permit.permit_number) &&
        url.protocol === 'https:' && !url.port && !url.username && !url.password && !url.hash &&
        url.hostname === 'socobd.com' && route === '/e-content/building-permit-pdf-generation.php' &&
        permit.raw?.source_section === 'City Buildings' && /^20\d{2}-\d{2}-\d{2}$/.test(permit.issued_date) &&
        url.searchParams.size === 2 && url.searchParams.get('startyear') === permit.issued_date &&
        url.searchParams.get('endyear') === permit.issued_date) return url.href;
    if (permit?.jurisdiction === 'Arvada' && permit.state === 'CO' &&
        /^(RES|COMM)\d{2}-\d{5}$/.test(permit.permit_number) &&
        permit.raw?.source_issued_validated === true && url.hostname === 'permits.arvada.org' &&
        route === '/etrakit3/search/permit.aspx' && !url.hash &&
        url.searchParams.size === 1 && url.searchParams.get('ActivityNo') === permit.permit_number) return url.href;
    if (permit?.jurisdiction === 'Westminster' && /^BLDG\d{2}-\d{4,}$/.test(permit.permit_number) &&
        permit.raw?.source_issued_validated === true && url.protocol === 'https:' &&
        !url.port && !url.username && !url.password && !url.hash &&
        url.hostname === 'develop.cityofwestminster.us' && route === '/etrakit/search/permit.aspx' &&
        url.searchParams.size === 1 && url.searchParams.get('ActivityNo') === permit.permit_number) return url.href;
    if (url.hostname === 'services.arcgis.com' && !url.hash && url.searchParams.getAll('where').length === 1) {
      if (permit.jurisdiction === 'Douglas County' &&
          route === '/setexoicorxdvrsj/arcgis/rest/services/all_permits_view/featureserver/0/query' &&
          url.searchParams.get('where') === "PERMIT_NUMBER = '" + permit.permit_number + "' AND JURISDICTION = 'Douglas County'") return url.href;
      if (permit.jurisdiction === 'Boulder' && permit.raw?.official_permit_id &&
          route === '/epkbjxrbz2veegwd/arcgis/rest/services/construction_permits/featureserver/0/query' &&
          url.searchParams.get('where') === "PermitID = '" + permit.raw.official_permit_id + "'") return url.href;
    }
    return '';
  },
  issuerScope(issuer) {
    if (issuer === 'Thornton') {
      return 'The City GIS collection is paused. Verified September through November permits link to exact City report pages. Other records retain their City GIS links.';
    }
    return issuer === 'Pikes Peak Regional Building Department'
      ? 'Verified scope: new detached homes, attached townhouses, duplexes and explicitly documented new commercial buildings from the official Pikes Peak reports.' : '';
  }
});

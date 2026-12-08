window.PermitDashboardConfig = Object.freeze({
  filename: 'colorado-construction-matching.csv',
  showConfidence: true,
  identity(permit) {
    return permit.jurisdiction === 'Boulder' ? permit.raw?.official_permit_id : null;
  },
  evidence(url, permit) {
    const route = url.pathname.toLowerCase();
    if (url.hostname === 'accela-aca.fcgov.com' && route === '/citizenaccess/cap/capdetail.aspx' &&
        url.searchParams.get('agencyCode') === 'FTCOLLINS' && url.searchParams.has('capID1')) return url.href;
    if (url.hostname === 'onlineportal.larimer.org' && url.hash.startsWith('#/permit/')) return url.href;
    if (permit?.jurisdiction === 'Denver' && /^20\d{2}-RESCON-\d{7}$/.test(permit.permit_number) &&
        url.hostname === 'services1.arcgis.com' &&
        route === '/zdb7qr0btyrg0xpl/arcgis/rest/services/odc_dev_residentialconstpermit_p/featureserver/316/query' &&
        url.searchParams.get('where') === `PERMIT_NUM = '${permit.permit_number}'` &&
        url.searchParams.get('f') === 'html') return url.href;
    if (permit?.jurisdiction === 'Thornton' && /^PR[RC]NEW20\d{7}$/.test(permit.permit_number) &&
        url.hostname === 'maps.thorntonco.gov' && route === '/citydevweb/rest/services/permits/mapserver/1/query' &&
        url.searchParams.get('where') === `PermitNumber = '${permit.permit_number}'` &&
        url.searchParams.get('f') === 'html') return url.href;
    if (url.hostname === 'services.arcgis.com' && route.endsWith('/query') && url.searchParams.has('where') &&
        (route.includes('/all_permits_view/') || route.includes('/construction_permits/'))) return url.href;
    return '';
  },
  issuerScope(issuer) {
    return issuer === 'Pikes Peak Regional Building Department'
      ? 'Verified scope: new single-family permits from the official Pikes Peak report.' : '';
  }
});

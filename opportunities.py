"""Evidence-linked opportunity checklist. Never grants contractual permission."""
RULES={
 'annual_max':('CUF optimisation','Compare permitted CUF levels and merchant opportunity costs; confirm revision timing and minimum obligations.'),
 'solar_cuf_cap':('CUF optimisation','Test maximum permitted PPA CUF against the alternative merchant allocation.'),
 'merchant_enabled':('Surplus sales','Compare approved merchant rights against no-merchant revenue case.'),
 'battery_merchant_enabled':('Storage revenue','Compare storage merchant dispatch against PPA-only dispatch and warranty usage.'),
 'tender_rules.green_purchase_pct':('Green procurement','Compare allowable purchase volumes with incremental renewable and battery CAPEX.'),
 'tender_rules.storage_required':('Storage optionality','If not mandated, evaluate zero-storage design as well as storage designs.'),
 'tender_rules.min_storage_hours':('Storage duration','Compare minimum compliant duration with larger configurations.'),
 'tender_rules.export_mw':('Grid sizing','Evaluate feasible installed capacity behind approved grid limit.'),
 'construction_months':('Construction timing','Compare construction schedules within the contractual deadline; test IDC.'),
 'tender_rules.daily_hours':('Peak delivery','Compare feasible battery duration and charging schedule against all required delivery blocks.'),
}
def identify(suggestions):
    rows=[]
    for s in suggestions:
        if s['field'] not in RULES:continue
        name,test=RULES[s['field']]
        if s['field'] in ('merchant_enabled','battery_merchant_enabled') and s['value'] is False:continue
        if s['field']=='tender_rules.storage_required' and s['value'] is True:continue
        if s['field']=='tender_rules.green_purchase_pct' and s['value']<=0:continue
        rows.append(dict(opportunity=name,scenario_to_test=test,field=s['field'],value=s['value'],file=s['file'],page=s['page'],clause=s['clause'],quote=s['quote'],evidence_status=s['evidence_status'],status='Review required' if s.get('selectable') else 'Blocked: unresolved evidence or conflict'))
    return rows

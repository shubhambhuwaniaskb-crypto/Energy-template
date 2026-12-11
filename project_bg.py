"""External developer-funded BG bridge, deliberately separate from SPV accounts."""
from datetime import date
from finance3 import monthshift, xirr, dated_npv
from corporate import bg

def attach_bg(x,result):
    amount=x.get('project_bg_amount_cr',0.)
    if not amount:return
    cod=date.fromisoformat(x['cod_date']).replace(day=1)
    before=int(x['project_bg_issue_before_cod_months']); after=int(x['project_bg_release_after_cod_months'])
    issue=monthshift(cod,-before); release=monthshift(cod,after)
    ledger=bg(dict(start=issue.isoformat(),months=before+after+1,guarantees=[dict(name='Project PBG',issue=issue.isoformat(),expiry=release.isoformat(),amount_cr=amount,margin_pct=x['project_bg_margin_pct'],commission_pct=x['project_bg_commission_pct'])]))
    merged={}
    for d,c in zip(result['cashflow_dates'],result['equity_cashflows']):merged[d]=merged.get(d,0.)+c
    for r in ledger['rows']:merged[r['date']]=merged.get(r['date'],0.)-r['cash_outflow_cr']
    dates=sorted(merged);cf=[merged[d] for d in dates];s=result['summary'];valid=s.get('equity_irr') is not None and s.get('debt_residual',1)<1e-6
    ledger.update(adjusted_dates=dates,adjusted_developer_cashflows=cf,adjusted_equity_xirr=xirr(cf,dates) if valid else None,adjusted_equity_npv=dated_npv(cf,dates,x['discount_rate']/100) if valid else None,issue=issue.isoformat(),expected_release=release.isoformat(),basis='External developer facility; excludes SPV funding and core tariff solver. Monthly commission, refundable cash collateral. No invocation assumed. XIRR suppressed when senior debt unresolved.')
    result['project_bg']=ledger;s.update(project_bg_amount_cr=amount,project_bg_peak_collateral_cr=ledger['peak_collateral_cr'],project_bg_total_commission_cr=ledger['total_fee_cr'],developer_xirr_after_external_bg=ledger['adjusted_equity_xirr'])

"""Explicit engineering and credit assumptions. Defaults preserve historical cases."""
RISK_DEFAULTS=dict(lender_merchant_recognition_pct=100.,lender_deduct_unfunded_replacement=False,insurance_basis='revenue',bess_power_cost=0.,battery_cycle_fade_pct_per_1000=0.,battery_retirement_health_pct=0.,battery_max_age_years=0.,lender_require_reviewed_contract=False)

def validate_risk(x):
    for k in ('lender_merchant_recognition_pct','battery_retirement_health_pct','battery_cycle_fade_pct_per_1000'):
        if not 0<=x[k]<=100:raise ValueError(k+' must be between 0 and 100.')
    if x['bess_power_cost']<0:raise ValueError('Battery power cost must be nonnegative.')
    if x['insurance_basis'] not in ('revenue','replacement_cost'):raise ValueError('Select revenue or asset cost insurance basis.')
    if x['battery_max_age_years']!=int(x['battery_max_age_years']) or not 0<=x['battery_max_age_years']<=25:raise ValueError('Battery age limit must be 0–25 whole years.')
    for k in ('lender_deduct_unfunded_replacement','lender_require_reviewed_contract'):
        if not isinstance(x[k],bool):raise ValueError(k+' must be true or false.')
    if x['battery_plan_mode']=='legacy' and (x['battery_cycle_fade_pct_per_1000'] or x['battery_retirement_health_pct'] or x['battery_max_age_years']):raise ValueError('Cycle ageing and retirement require annual, periodic, custom or no augmentation mode.')
    return x

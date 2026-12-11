"""Independent illustrative assumptions, not market estimates or client data."""
from copy import deepcopy
DEFAULTS=dict(project='Illustrative Hybrid Project',site='Client to specify',bid_mw=100.,solar_mwp=150.,wind_mw=80.,bess_mwh=240.,years=25,tariff=4.8,penalty=2.,merchant_enabled=False,merchant_tariff=3.5,resolution=15,solar_deg=.55,wind_deg=.2,bess_first_deg=2.,bess_deg=1.8,bess_hours=3.,dod=85.,rte=88.,solar_cost=3.0,solar_gst=8.9,wind_cost=8.0,wind_gst=0.,bess_cost=1.2,bess_gst=0.,grid_cost=35.,other_cost=15.,solar_om=.045,wind_om=.12,bess_om=.012,om_escalation=4.,bess_free_years=0.,lease_per_mwp=.02,lease_escalation=3.,fixed_om=.8,insurance_pct=.35,debt_pct=80.,interest=8.75,pre_interest=9.25,debt_years=17,moratorium=0,construction_months=18,debt_fee=1.,equity_fee=0.,tax=25.,tax_dep=15.,accel_dep=15.,accel_years=0,dsra_months=3.,dsra_mode='cash',target_irr=14.,target_dscr=1.3,debt_style='sculpted',max_iterations=2000,tolerance=1e-7,replace_year=13,replace_cost=.8,replace_decline=2.,min_profile=[0.]*24,max_profile=[100.]*24,annual_min=[100.]*25,cod_year=2029,book_dep=4.,bg_fee=1.,aux_pct=1.,ppa_escalation=0.,price_mode='annual',price_escalation=2.,annual_prices=[round(3.5*1.02**i,4) for i in range(25)],price_unit='INR/kWh',annual_cuf=35.,dispatch_mode='as_generated',wc_days=45.,discount_rate=11.,storage_strategy='maximum_delivery',charge_mw=0.,discharge_mw=0.,initial_soc_pct=0.,efficiency_split='symmetric',input_mode='summary',debt_sizing='dscr_cap',refinance_enabled=False,refinance_year=6,refinance_rate=8.,refinance_dscr=1.3,refinance_topup=0.,refinance_fee=.75,prepayment_fee=.5,balloon_payment=False,construction_insurance_pct=.3,tax_holiday=0,penalty_mode='annual',annual_profile_mode='fixed_hourly',annual_max=[100.]*25,monthly_cuf=[0.]*12,degradation_timing='end_year',power_rating_basis='nominal',generation_aux_basis='all',replacement_pct=100.,merchant_charge=.05,dsm_charge=0.,transmission_charge=0.,psm_charge=0.,green_enabled=False,green_limit_pct=0.,solar_repower_year=0)
FINANCE=dict(offtaker_mode='none',offtaker_amount=0.,offtaker_dividend_enabled=False,offtaker_interest_enabled=False,offtaker_interest_rate=0.,offtaker_interest_start=1,offtaker_dividend_mode='paid_in',offtaker_dividend_pct=0.,cod_date='',funding_order='proportionate',funding_timing='mid',construction_profile='s_curve',construction_weights=[],component_phasing='',debt_available_month=1,ccd_share=0.,ncd_share=0.,ccd_rate=10.,ncd_rate=10.5,ccd_fee=0.,ncd_fee=0.,ccd_pre_rate=0.,ncd_pre_rate=0.,ccd_interest_start=1,ccd_payment_start=1,ccd_conversion_year=25,ncd_maturity=12,sponsor_interest_deductible_pct=0.,interest_deduction_ebitda_pct=0.,mmra_bess=True,mmra_inverter=False,mmra_bess_start=4,mmra_inverter_start=3,mmra_rate=6.,mmra_cfads=True,inverter_year=0,inverter_cost=0.,land_cost=0.,deferred_tax=True,distribution_policy='retained_profit',terminal_cash_release=True)
DEFAULTS.update(FINANCE)
DEFAULTS.update(strict_chronology=False)
DEFAULTS.update(curve_tail_mode='hold',curve_tail_escalation=0.)

from cost_register import COST_DEFAULTS
DEFAULTS.update(COST_DEFAULTS)

from decision import DECISION_DEFAULTS
DEFAULTS.update(DECISION_DEFAULTS)

from land import LAND_DEFAULTS
DEFAULTS.update(LAND_DEFAULTS)

from battery import BATTERY_DEFAULTS
DEFAULTS.update(BATTERY_DEFAULTS)

from risk import RISK_DEFAULTS
DEFAULTS.update(RISK_DEFAULTS)

DEFAULTS.update(pss_mw=0.,connectivity_mw=0.,grid_limit_mode="legacy",evaluation_mode="screening")

DEFAULTS.update(solar_profile_basis="net_ac",wind_profile_basis="net_ac")

from standalone import STANDALONE_DEFAULTS
DEFAULTS.update(STANDALONE_DEFAULTS)

# Optional market screening cap (zero disables); developer-funded external project BG.
DEFAULTS.update(merchant_price_ceiling=0.,project_bg_amount_cr=0.,project_bg_margin_pct=0.,project_bg_commission_pct=0.,project_bg_issue_before_cod_months=15.,project_bg_release_after_cod_months=3.)

# Optional project-specific ceiling on installed battery energy; zero disables.
DEFAULTS.update(project_bess_limit_mwh=0.)

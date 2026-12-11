"""Generate editable, data-linked CXO screening presentations."""
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from io import BytesIO

def make_report(r):
    s=r['summary']; a=r['annual']; x=r['effective_inputs']; p=Presentation();p.slide_width=Inches(13.333);p.slide_height=Inches(7.5)
    def fmt(v):return 'N/A' if v is None else f'{v:,.2f}' if isinstance(v,(int,float)) else str(v)
    def slide(title,subtitle,rows):
        sl=p.slides.add_slide(p.slide_layouts[6]);sl.background.fill.solid();sl.background.fill.fore_color.rgb=RGBColor(245,249,248)
        def text(t,l,top,w,h,size,col,bold=False):
            sh=sl.shapes.add_textbox(Inches(l), Inches(top), Inches(w), Inches(h));tf=sh.text_frame;tf.word_wrap=True;tf.text=str(t);q=tf.paragraphs[0];q.font.name='Aptos';q.font.size=Pt(size);q.font.bold=bold;q.font.color.rgb=RGBColor(*col)
        text('RENEWABLEEGRID  /  INVESTMENT SCREENING',.65,.28,12,.35,12,(17,112,99),True);text(title,.65,.8,12,.8,32,(19,47,62),True);text(subtitle,.65,1.6,12,.55,15,(65,90,100));
        for i,(k,v) in enumerate(rows):
            top=2.25+i*.62;text(k,.75,top,5.6,.55,18,(54,80,91));text(v,6.4,top,6.1,.55,18,(19,47,62),True)
        text('Preliminary model scenario • Assumptions and contract require independent validation',.65,7.03,12,.3,11,(65,90,100))
    slide('Investment overview',x['project'],[('Contracted capacity',fmt(x['bid_mw'])+' MW'),('PPA tariff','INR '+fmt(s['tariff'])+'/kWh'),('Total project cost','INR '+fmt(s['capex'])+' Cr'),('Developer XIRR',fmt(s['equity_irr'])+'%'),('Minimum DSCR',fmt(s['min_dscr'])+'x'),('Modelled debt feasibility',str(s['debt_feasible']))])
    slide('Technology and delivery','Year 1 operational summary',[('Solar / wind',fmt(x['solar_mwp'])+' MWp / '+fmt(x['wind_mw'])+' MW'),('Storage',fmt(x['bess_mwh'])+' MWh'),('PPA supply / demand',fmt(a[0]['supplied_mwh'])+' / '+fmt(a[0]['required_mwh'])+' MWh'),('Merchant sales',fmt(a[0]['sold_mwh'])+' MWh'),('Green power purchases',fmt(a[0].get('green_purchase_mwh',0))+' MWh'),('Life-of-project penalties','INR '+fmt(sum(y['penalty'] for y in a))+' Cr')])
    slide('Funding and contractual risks','Not a bid approval or lender certification',[('Senior debt','INR '+fmt(s['debt'])+' Cr'),('Developer funding','INR '+fmt(s['developer_funding'])+' Cr'),('Offtaker equity','INR '+fmt(s.get('offtaker_equity',0))+' Cr'),('Hard tender rules','Pass' if x['tender_rules']['enabled'] and all(y.get('tender_pass',False) for y in a) else 'Fail / not assessed'),('Repeated shortfall screen','Flagged' if any(y.get('repeat_shortfall_risk',False) for y in a) else 'No flag in model'),('Contract reviewed by user',str(x['tender_rules'].get('confirmed',False)))])
    if 'epc_cash_recovered' in s:
        slide('Sponsor economics and credit screen','SPV investment and group EPC returns are separate',[('SPV developer XIRR',fmt(s['equity_irr'])+'%'),('Group developer XIRR',fmt(s['group_equity_irr'])+'%'),('EPC cash recovery','INR '+fmt(s['epc_cash_recovered'])+' Cr'),('Lender excluded margin','INR '+fmt(s['epc_lender_excluded_margin'])+' Cr'),('Additional sponsor support','INR '+fmt(s['additional_equity'])+' Cr'),('Strict decision screen',str(s['decision_screen_pass']))])
    b=BytesIO();p.save(b);return b.getvalue()

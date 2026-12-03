from decimal import Decimal as D, ROUND_HALF_UP, localcontext
from datetime import date, datetime, time
from calendar import monthrange

def dec(x):
    v=D(str(x));
    if not v.is_finite(): raise ValueError('Número inválido')
    return v

def money(x): return dec(x).quantize(D('.01'), rounding=ROUND_HALF_UP)
def cents(x): return int(money(x)*100)
def sol(x): return f'{D(x)/100:,.2f}'
def days(a,b):
    if b<a: raise ValueError('Fechas invertidas')
    return (b.year-a.year)*360+(b.month-a.month)*30+min(b.day,30)-min(a.day,30)
def effective(rate,kind,period,cap,d):
    j=dec(rate)/100; p=int(period); d=int(d)
    if j<0 or p<=0 or d<0: raise ValueError('Tasa o período inválido')
    with localcontext() as ctx:
        ctx.prec=40
        if kind=='NOMINAL':
            c=int(cap or 0)
            if c<=0 or p%c: raise ValueError('Capitalización nominal incompatible')
            return (1+j/(D(p)/c))**(D(d)/c)-1
        if kind!='EFECTIVA': raise ValueError('Tipo de tasa inválido')
        return (1+j)**(D(d)/p)-1

def month(d,n,day):
    z=d.year*12+d.month-1+n; y,m=divmod(z,12); m+=1
    return date(y,m,min(int(day),monthrange(y,m)[1]))
def cycle(when,cut,cuttime,pay):
    t=datetime.fromisoformat(when) if isinstance(when,str) else when
    cutdate=month(t.date(),0,cut)
    if t>=datetime.combine(cutdate,time.fromisoformat(cuttime)):
        cutdate=month(cutdate,1,cut)
    due=month(cutdate,0,pay)
    if due<cutdate or int(pay)<int(cut): due=month(cutdate,1,pay)
    return cutdate,due

def schedule(capital_cents,tem,n,grace_end,payday):
    if n<1 or capital_cents<=0 or tem<0: raise ValueError('Capital, tasa o plazo inválido')
    with localcontext() as ctx:
        ctx.prec=40
        c=D(capital_cents)/100
        r=c/n if tem==0 else c*tem/(1-(1+tem)**(-n))
        regular=cents(r); bal=capital_cents; rows=[]
        for k in range(1,n+1):
            interest=cents(D(bal)/100*tem)
            amort=bal if k==n else regular-interest
            if amort<=0 or (k<n and amort>=bal): raise ValueError('Cuotas incompatibles con redondeo')
            rows.append(dict(n=k,due=month(grace_end,k,payday).isoformat(),opening=bal,interest=interest,principal=amort,total=interest+amort,closing=bal-amort))
            bal-=amort
        return rows

def interest(c,rate): return cents(D(c)/100*rate)

def fmt_rate(r):
    """Formatea una tasa efectiva (factor decimal) con 7 decimales en porcentaje y factor."""
    v = dec(r)
    pct = (v * D('100')).quantize(D('0.0000001'), rounding=ROUND_HALF_UP)
    fac = v.quantize(D('0.0000001'), rounding=ROUND_HALF_UP)
    return f'{pct}% (factor {fac})'

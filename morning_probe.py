"""Throwaway: dry run of the quarterly loader (counts only)."""
import nse_quarterly_load as q
S = "TCS,HDFCBANK,BAJFINANCE,SBILIFE,ICICIGI,ABB,M&M,ITC,VEDL,MRF,LICI,GICRE,ETERNAL,DIXON,LT,IRFC,NAUKRI,360ONE,GODREJPROP,PAYTM"
q.main(["results", "--dry-run", "--symbols", S]); q.main(["ownership", "--dry-run", "--symbols", S])

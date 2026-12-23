"""Throwaway: dry run of the quarterly loader on 120 companies (counts only)."""
import nse_industry, nse_quarterly_load as q
S = ",".join(sorted(nse_industry.members())[::4])
q.main(["results", "--dry-run", "--symbols", S, "--max-minutes", "60"])

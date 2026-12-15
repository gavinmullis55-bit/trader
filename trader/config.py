"""Strategy parameters. Chosen up front from the published literature, not tuned to the backtest."""

# Diversified, liquid ETFs across asset classes.
RISK_ASSETS = ["SPY", "QQQ", "IWM", "EFA", "EEM", "VNQ", "GLD", "DBC", "TLT", "IEF"]
# Where money sits when an asset fails the trend filter.
CASH_ASSET = "SHY"
UNIVERSE = RISK_ASSETS + [CASH_ASSET]

TOP_N = 3                      # number of assets held
LOOKBACKS = (63, 126, 252)     # ~3, 6, 12 months in trading days; score = mean return
COST_BPS = 5.0                 # assumed cost per dollar traded (spread + slippage), backtest only

# Live trading
DRIFT_BAND = 0.05              # only trade a position that is more than 5% of equity off target
CASH_BUFFER = 0.01             # keep 1% of equity uninvested so buys never exceed buying power
MIN_ORDER_USD = 5.0

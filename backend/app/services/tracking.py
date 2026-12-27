from app.services import order_simulator as _m

globals().update({k: getattr(_m, k) for k in dir(_m) if not k.startswith("__")})

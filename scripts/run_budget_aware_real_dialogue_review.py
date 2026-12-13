"""Original frozen PNG review with immediate provider-budget stop handling."""
import run_png_real_dialogue_review as png
from review_budget_guard import install_budget_guard

install_budget_guard(png.guarded.base)

if __name__ == '__main__':
    raise SystemExit(png.guarded.base.main())

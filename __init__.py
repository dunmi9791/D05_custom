# -*- coding: utf-8 -*-

from . import controllers
from . import models
from . import wizards


def post_init_hook(env):
    """Populate each company's minimum from the current sales price.

    Upgrades run the same function from the migration scripts. Both paths are
    idempotent and use SQL so existing below-floor orders and pricelist lines
    do not abort the install.
    """
    from odoo.addons.D05_custom.models.price_floor import populate_minimum_prices
    populate_minimum_prices(env)

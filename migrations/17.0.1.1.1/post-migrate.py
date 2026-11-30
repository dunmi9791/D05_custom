# -*- coding: utf-8 -*-
"""Upgrade hook for 17.0.1.1.1.

Copies the sales price (or a legacy global minimum, when one was saved)
into each company's minimum. Existing per-company values are not overwritten.
"""


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api
    from odoo.addons.D05_custom.models.price_floor import populate_minimum_prices

    env = api.Environment(cr, SUPERUSER_ID, {})
    populate_minimum_prices(env)
    cr.execute("DROP TABLE IF EXISTS d05_minimum_price_legacy")

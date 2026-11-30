# -*- coding: utf-8 -*-
"""Keep a previously stored global minimum across the move to per-company values.

17.0.1.1.0 stored ``minimum_price`` on ``product_template``. This version
stores one value per company in ``ir.property``. The column is still present
when this script runs. Copy it aside so the post-migrate can apply that
choice to every company, including an explicit zero.
"""


def migrate(cr, version):
    cr.execute(
        """
        SELECT column_name
          FROM information_schema.columns
         WHERE table_schema = 'public'
           AND table_name = 'product_template'
           AND column_name IN ('minimum_price', 'minimum_price_initialized')
        """
    )
    columns = {row[0] for row in cr.fetchall()}
    if 'minimum_price' not in columns:
        return
    initialized = (
        "COALESCE(minimum_price_initialized, FALSE)"
        if 'minimum_price_initialized' in columns
        else "FALSE"
    )
    cr.execute("DROP TABLE IF EXISTS d05_minimum_price_legacy")
    cr.execute(
        """
        CREATE TABLE d05_minimum_price_legacy (
            product_tmpl_id integer PRIMARY KEY,
            minimum_price double precision,
            initialized boolean
        )
        """
    )
    cr.execute(
        """
        INSERT INTO d05_minimum_price_legacy (product_tmpl_id, minimum_price, initialized)
        SELECT id, COALESCE(minimum_price, 0), %s
          FROM product_template
        """ % initialized
    )

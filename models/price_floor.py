# -*- coding: utf-8 -*-
"""Shared helpers for the per-branch minimum selling price.

A minimum of zero means that company has no floor for the product. Selling
prices may then be anything in that company, including zero.

The amount is company-dependent (``ir.property``), one value per
``res.company``. Odoo does not store a company property that equals the
field default, so an explicit zero would look like "never set" and the next
upgrade would copy ``list_price`` back. ``minimum_price_set`` is the flag
that records the choice, including zero.

``group_credit_control`` implies ``account.group_account_manager``, and Odoo
copies implied groups onto the user. ``has_group('account.group_account_manager')``
is therefore true for Credit Control. The floor check denies Credit Control
first, then allows Billing Administrator. Settings (``base.group_system``)
is allowed even when that user is also in Credit Control.
"""
from odoo.tools import float_compare, formatLang

# People who may set selling prices (catalog, pricelist, sale line) but not
# the floor. Accountants are included so they can raise a sales price when
# they need room for a higher minimum. Settings is included so the
# administrator is not locked out of the catalog. Credit Control inherits
# Billing Administrator, so those users can change selling prices too; they
# still cannot change the floor (see ``user_can_set_minimum``).
SELLING_PRICE_GROUP_XMLIDS = (
    'base.group_system',
    'account.group_account_manager',
    'D05_custom.group_sales_order_price_manager',
    'D05_custom.group_price_manager',
)

# May edit a product in general (name, category, and so on). Price-manager
# groups are deliberately not in this list: they receive product write access
# only so they can change ``list_price``, and ``write`` rejects other fields
# unless the user is also in one of these groups.
PRODUCT_ADMIN_GROUP_XMLIDS = (
    'base.group_system',
    'account.group_account_manager',
    'sales_team.group_sale_manager',
    'stock.group_stock_manager',
)


def price_digits(env):
    return env['decimal.precision'].precision_get('Product Price')


def as_price(value):
    if value in (None, False):
        return 0.0
    return float(value)


def prices_differ(env, left, right):
    return float_compare(as_price(left), as_price(right), precision_digits=price_digits(env)) != 0


def price_below(env, amount, floor):
    return float_compare(as_price(amount), as_price(floor), precision_digits=price_digits(env)) < 0


def floor_is_active(env, amount):
    """Zero or less is "no floor", matching an explicit accountant choice."""
    return float_compare(as_price(amount), 0.0, precision_digits=price_digits(env)) > 0


def user_has_any_group(env, xmlids):
    if env.su:
        return True
    user = env.user
    return any(user.has_group(xmlid) for xmlid in xmlids)


def user_can_set_minimum(env):
    """Billing Administrator and Settings. Credit Control is refused.

    Credit Control implies Billing Administrator, so the implied group is on
    the user record. A plain ``has_group`` check cannot separate them.
    """
    if env.su:
        return True
    user = env.user
    if user.has_group('base.group_system'):
        return True
    if user.has_group('D05_custom.group_credit_control'):
        return False
    return user.has_group('account.group_account_manager')


def format_amount(env, amount, currency=None):
    if currency:
        return formatLang(env, as_price(amount), currency_obj=currency)
    return formatLang(env, as_price(amount), dp='Product Price')


def convert_amount(env, amount, from_currency, to_currency, company, date):
    if not from_currency or not to_currency or from_currency == to_currency:
        return as_price(amount)
    return from_currency._convert(as_price(amount), to_currency, company, date)


def _property_field_id(env, name):
    field = env['ir.model.fields']._get('product.template', name)
    if not field:
        raise RuntimeError("Field product.template.%s is not installed yet." % name)
    return field.id


def populate_minimum_prices(env):
    """Copy ``list_price`` into each company's minimum once.

    Idempotent. A company that already has ``minimum_price_set`` is left
    alone, including an explicit zero. Uses SQL so the ORM floor checks do
    not run: existing orders and pricelist lines may already sit under
    ``list_price``, and this upgrade has to install anyway.

    If a previous install stored a single global ``minimum_price`` column,
    ``migrations/17.0.1.1.1/pre-migrate.py`` copies it into
    ``d05_minimum_price_legacy`` before the column stops being the field.
    That value, when marked initialized, is what every company receives.
    """
    cr = env.cr
    price_field_id = _property_field_id(env, 'minimum_price')
    flag_field_id = _property_field_id(env, 'minimum_price_set')
    cr.execute(
        """
        SELECT split_part(res_id, ',', 2)::int, company_id
          FROM ir_property
         WHERE fields_id = %s
           AND company_id IS NOT NULL
           AND res_id LIKE 'product.template,%%'
        """,
        [flag_field_id],
    )
    initialized = {(product_id, company_id) for product_id, company_id in cr.fetchall()}

    legacy = {}
    cr.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
             WHERE table_schema = 'public' AND table_name = 'd05_minimum_price_legacy'
        )
        """
    )
    if cr.fetchone()[0]:
        cr.execute(
            "SELECT product_tmpl_id, minimum_price, initialized FROM d05_minimum_price_legacy"
        )
        legacy = {
            product_id: (amount, bool(done))
            for product_id, amount, done in cr.fetchall()
        }

    cr.execute("SELECT id, COALESCE(list_price, 0) FROM product_template")
    products = cr.fetchall()
    cr.execute("SELECT id FROM res_company")
    company_ids = [row[0] for row in cr.fetchall()]
    uid = env.uid or 1
    for product_id, list_price in products:
        legacy_row = legacy.get(product_id)
        if legacy_row and legacy_row[1]:
            amount = legacy_row[0] or 0.0
        else:
            amount = list_price or 0.0
        for company_id in company_ids:
            if (product_id, company_id) in initialized:
                continue
            res_id = 'product.template,%s' % product_id
            cr.execute(
                """
                INSERT INTO ir_property (
                    name, fields_id, company_id, res_id, type, value_integer,
                    create_uid, write_uid, create_date, write_date
                )
                SELECT 'minimum_price_set', %s, %s, %s, 'boolean', 1,
                       %s, %s, (NOW() AT TIME ZONE 'UTC'), (NOW() AT TIME ZONE 'UTC')
                 WHERE NOT EXISTS (
                    SELECT 1 FROM ir_property
                     WHERE fields_id = %s AND company_id = %s AND res_id = %s
                 )
                """,
                [flag_field_id, company_id, res_id, uid, uid, flag_field_id, company_id, res_id],
            )
            if amount:
                cr.execute(
                    """
                    INSERT INTO ir_property (
                        name, fields_id, company_id, res_id, type, value_float,
                        create_uid, write_uid, create_date, write_date
                    )
                    SELECT 'minimum_price', %s, %s, %s, 'float', %s,
                           %s, %s, (NOW() AT TIME ZONE 'UTC'), (NOW() AT TIME ZONE 'UTC')
                     WHERE NOT EXISTS (
                        SELECT 1 FROM ir_property
                         WHERE fields_id = %s AND company_id = %s AND res_id = %s
                     )
                    """,
                    [
                        price_field_id, company_id, res_id, amount, uid, uid,
                        price_field_id, company_id, res_id,
                    ],
                )
            initialized.add((product_id, company_id))
    env['product.template'].invalidate_model(['minimum_price', 'minimum_price_set'])
    env['ir.property'].invalidate_model()

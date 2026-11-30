# -*- coding: utf-8 -*-
"""Floor checks for ``product.pricelist.item``.

Covered when the rule names a product or a variant:

* fixed price
* percentage (discount) price, computed from the current base
* formula price, computed from the current base, discount, surcharge,
  rounding, and margins

The computed price is evaluated at ``min_quantity`` (or 1 when that is 0),
in the product's unit of measure, on today's date, in the pricelist currency.
The product minimum for the company being checked is converted into that
currency with today's rate.

A rule with a company is checked against that company's minimum only.
A shared rule (no company) is checked against every company's minimum,
because the same price can be used in every branch. A company whose
minimum is zero does not constrain the rule. A branch created later is
not rechecked until the rule is saved again; the sale order of that
branch still enforces its own minimum.

Not covered on the rule itself (the sale order line still refuses the price):

* rules that apply to a category or to all products
* a later change in cost, in another pricelist used as the base, or in the
  currency rate after the rule was saved
* a base pricelist whose own rules change later

A minimum of zero on the product skips the check for that product.
"""
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

from .price_floor import (
    SELLING_PRICE_GROUP_XMLIDS,
    convert_amount,
    floor_is_active,
    format_amount,
    price_below,
    user_has_any_group,
)


class ProductPricelistItem(models.Model):
    _inherit = 'product.pricelist.item'

    default_code = fields.Char(
        string='Internal Reference',
        compute='_compute_default_code',
        store=True,
        index=True,
        help="Product internal reference, kept on the line so the pricelist "
             "list can be searched without joining the product on every keystroke.",
    )

    @api.depends('product_id.default_code', 'product_tmpl_id.default_code', 'applied_on')
    def _compute_default_code(self):
        for item in self:
            if item.product_id:
                item.default_code = item.product_id.default_code
            elif item.product_tmpl_id:
                item.default_code = item.product_tmpl_id.default_code
            else:
                item.default_code = False

    def _d05_check_can_edit_lines(self):
        if user_has_any_group(self.env, SELLING_PRICE_GROUP_XMLIDS):
            return
        raise AccessError(_(
            "Only a sales price manager or an accountant can change pricelist lines."
        ))

    def _d05_align_scope_with_product(self, vals, current=None):
        """Keep a chosen product when the scope is still "all products".

        Odoo 17 drops ``product_id`` and ``product_tmpl_id`` on create and
        write when ``applied_on`` is ``3_global``. With advanced pricelists
        enabled, selecting a product does not change that default, so the
        saved line would price every product and skip the per-product floor.
        """
        vals = dict(vals)
        if vals.get('applied_on') not in (None, False, '3_global'):
            return vals
        applied_on = vals.get('applied_on') or (current.applied_on if current else '3_global')
        if applied_on not in (False, '3_global'):
            return vals
        if 'product_id' in vals:
            product_id = vals.get('product_id')
        else:
            product_id = current.product_id.id if current else False
        if 'product_tmpl_id' in vals:
            template_id = vals.get('product_tmpl_id')
        else:
            template_id = current.product_tmpl_id.id if current else False
        if product_id:
            vals['applied_on'] = '0_product_variant'
        elif template_id:
            vals['applied_on'] = '1_product'
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        self._d05_check_can_edit_lines()
        prepared = [self._d05_align_scope_with_product(vals) for vals in vals_list]
        return super().create(prepared)

    def write(self, vals):
        self._d05_check_can_edit_lines()
        if len(self) == 1:
            vals = self._d05_align_scope_with_product(vals, current=self)
        return super().write(vals)

    def unlink(self):
        self._d05_check_can_edit_lines()
        return super().unlink()

    def _d05_products_for_floor(self):
        self.ensure_one()
        if self.applied_on == '0_product_variant' and self.product_id:
            return self.product_id
        if self.applied_on == '1_product' and self.product_tmpl_id:
            return self.product_tmpl_id.product_variant_ids
        return self.env['product.product']

    def _d05_companies_for_floor(self, companies=None):
        """Company of the rule, or every company when the pricelist is shared.

        ``companies`` limits a shared rule to the branches whose floor just
        changed. A rule that already names a company never looks at the others.
        """
        self.ensure_one()
        if self.company_id:
            targets = self.company_id
        elif companies:
            targets = companies
        else:
            targets = self.env['res.company'].sudo().search([])
        if companies and self.company_id:
            targets = targets.filtered(lambda company: company in companies)
        return targets

    def _d05_check_price_floor(self, companies=None):
        for item in self:
            products = item._d05_products_for_floor()
            if not products:
                continue
            targets = item._d05_companies_for_floor(companies)
            if not targets:
                continue
            quantity = item.min_quantity or 1.0
            date = fields.Datetime.now()
            currency = item.currency_id or self.env.company.currency_id
            breaches = []
            for company in targets:
                for product in products:
                    minimum = product._d05_minimum_price_for(company)
                    if not floor_is_active(self.env, minimum):
                        continue
                    price = item.sudo().with_company(company)._compute_price(
                        product, quantity, product.uom_id, date, currency=currency,
                    )
                    minimum = convert_amount(
                        self.env,
                        minimum,
                        product.sudo().with_company(company).currency_id,
                        currency,
                        company,
                        fields.Date.context_today(item),
                    )
                    if price_below(self.env, price, minimum):
                        breaches.append((product, company, price, minimum))
            if breaches:
                details = ', '.join(
                    _("%(company)s minimum %(minimum)s") % {
                        'company': company.display_name,
                        'minimum': format_amount(self.env, minimum, currency),
                    }
                    for _product, company, _price, minimum in breaches[:5]
                )
                product = breaches[0][0]
                price = breaches[0][2]
                raise UserError(_(
                    "The pricelist price of %(product)s on %(pricelist)s would be "
                    "%(price)s, which is below the minimum (%(details)s).",
                    product=product.display_name,
                    pricelist=item.pricelist_id.display_name,
                    price=format_amount(self.env, price, currency),
                    details=details,
                ))

    @api.constrains(
        'applied_on', 'product_tmpl_id', 'product_id', 'min_quantity',
        'compute_price', 'fixed_price', 'percent_price', 'base', 'base_pricelist_id',
        'price_discount', 'price_surcharge', 'price_round',
        'price_min_margin', 'price_max_margin', 'currency_id',
    )
    def _d05_constrain_price_floor(self):
        self._d05_check_price_floor()

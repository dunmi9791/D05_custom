# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare

from .price_floor import (
    PRODUCT_ADMIN_GROUP_XMLIDS,
    SELLING_PRICE_GROUP_XMLIDS,
    as_price,
    floor_is_active,
    format_amount,
    populate_minimum_prices,
    price_below,
    price_digits,
    prices_differ,
    user_can_set_minimum,
    user_has_any_group,
)


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    minimum_price = fields.Float(
        string='Minimum Price',
        digits='Product Price',
        company_dependent=True,
        default=0.0,
        help="Lowest selling price an accountant allows for this product in the "
             "company you are currently using. Switch company to set another "
             "branch. Sales prices, pricelist prices, and discounted order lines "
             "in that company cannot go below it. Zero means that branch has no floor.",
    )
    minimum_price_set = fields.Boolean(
        string='Minimum Price Set',
        company_dependent=True,
        default=False,
        help="Technical flag. Marks that this company already has a minimum, "
             "including an explicit zero, so the upgrade does not copy the "
             "sales price again.",
    )

    def _d05_can_set_minimum(self):
        return user_can_set_minimum(self.env)

    def _d05_can_set_selling_price(self):
        return user_has_any_group(self.env, SELLING_PRICE_GROUP_XMLIDS)

    def _d05_is_product_admin(self):
        return user_has_any_group(self.env, PRODUCT_ADMIN_GROUP_XMLIDS)

    def _d05_floor_companies(self):
        """Companies whose floor applies to this product's shared sales price.

        A product tied to one company is checked against that company only.
        A shared product uses every company, because ``list_price`` is one
        amount for all branches.
        """
        self.ensure_one()
        if self.company_id:
            return self.company_id
        return self.env['res.company'].sudo().search([])

    def _d05_check_price_permissions(self, vals, creating=False):
        """Block the wrong role from moving the floor or the sales price.

        Creating a product may set the initial sales price: there is no
        previous price to protect, and product creation stays with the
        existing product managers. Changing it afterwards is limited to
        price managers and accountants.
        """
        if self.env.su:
            return
        if 'minimum_price' in vals and not self._d05_can_set_minimum():
            product = self[:1].display_name or _('this product')
            raise AccessError(_(
                "Only an accountant (Billing Administrator) or a system administrator "
                "can set the minimum price of %(product)s. Credit Control cannot.",
                product=product,
            ))
        if self and 'list_price' in vals and not self._d05_can_set_selling_price():
            changed = self.filtered(
                lambda template: prices_differ(self.env, vals['list_price'], template.list_price)
            )
            if changed:
                raise AccessError(_(
                    "Only a sales price manager or an accountant can change the sales "
                    "price of %(product)s.",
                    product=', '.join(changed.mapped('display_name')),
                ))
        if self and not self._d05_is_product_admin():
            extra = set(vals) - {'list_price'}
            if extra:
                raise AccessError(_(
                    "You can change the sales price, but not other product fields (%(fields)s).",
                    fields=', '.join(sorted(extra)),
                ))

    def _d05_price_gap(self, list_price, minimum):
        if not floor_is_active(self.env, minimum):
            return 0.0
        return as_price(minimum) - as_price(list_price)

    def _d05_check_floor_after_price_change(self, previous, creating=False):
        """Refuse a change that opens a wider gap under any branch floor.

        The sales price is shared. It cannot sit further below any company's
        minimum. A company minimum that was already above the sales price
        (data loaded by the upgrade, for example) can stay; the gap for that
        company is not allowed to grow. Pricelist lines for a company whose
        floor rose, or whose catalog price dropped, are rechecked.
        """
        digits = price_digits(self.env)
        for template in self:
            old = previous.get(template.id) or {}
            old_list = old.get('list_price', template.list_price)
            old_map = old.get('minimum_by_company') or {}
            list_dropped = price_below(self.env, template.list_price, old_list)
            companies_to_recheck = self.env['res.company']
            for company in template._d05_floor_companies():
                old_min = old_map.get(company.id, 0.0)
                # sudo: the editor may not belong to every branch, and the
                # shared sales price is still checked against each floor.
                new_min = template.sudo().with_company(company).minimum_price
                old_gap = template._d05_price_gap(old_list, old_min)
                new_gap = template._d05_price_gap(template.list_price, new_min)
                if float_compare(new_gap, max(old_gap, 0.0), precision_digits=digits) > 0:
                    raise UserError(_(
                        "The sales price of %(product)s (%(price)s) cannot be lower than "
                        "its minimum price for %(company)s (%(minimum)s). Raise the sales "
                        "price, or set a lower minimum in that company.",
                        product=template.display_name,
                        company=company.display_name,
                        price=format_amount(self.env, template.list_price, template.currency_id),
                        minimum=format_amount(self.env, new_min, template.currency_id),
                    ))
                floor_raised = price_below(self.env, old_min, new_min)
                if floor_is_active(self.env, new_min) and (creating or list_dropped or floor_raised):
                    companies_to_recheck |= company
            if companies_to_recheck:
                template._d05_check_pricelist_items_against_floor(companies_to_recheck)

    def _d05_snapshot_prices(self):
        snapshot = {}
        for template in self:
            companies = template._d05_floor_companies()
            snapshot[template.id] = {
                'list_price': template.list_price,
                'minimum_by_company': {
                    company.id: template.sudo().with_company(company).minimum_price
                    for company in companies
                },
            }
        return snapshot

    def _d05_check_pricelist_items_against_floor(self, companies):
        """Reject a higher floor or a lower sales price that existing rules would break.

        Only rules for ``companies`` are considered, plus shared rules (no
        company), which are checked against those same companies. Category-wide
        and global rules are not scanned here. A single fixed price cannot be
        compared with every product. Those rules are enforced when a sale
        order line takes the computed price.
        """
        items = self.env['product.pricelist.item'].sudo().search([
            '|',
            ('product_tmpl_id', 'in', self.ids),
            ('product_id', 'in', self.mapped('product_variant_ids').ids),
        ])
        items = items.filtered(lambda item: not item.company_id or item.company_id in companies)
        items._d05_check_price_floor(companies)

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for vals in vals_list:
            vals = dict(vals)
            self._d05_check_price_permissions(vals, creating=True)
            if 'minimum_price' in vals:
                vals['minimum_price_set'] = True
            prepared.append(vals)
        records = super().create(prepared)
        records._d05_check_floor_after_price_change(
            {
                record.id: {'list_price': 0.0, 'minimum_by_company': {}}
                for record in records
            },
            creating=True,
        )
        return records

    def write(self, vals):
        vals = dict(vals)
        self._d05_check_price_permissions(vals)
        if 'minimum_price' in vals:
            vals['minimum_price_set'] = True
        previous = {}
        if 'list_price' in vals or 'minimum_price' in vals:
            previous = self._d05_snapshot_prices()
        result = super().write(vals)
        if previous:
            self._d05_check_floor_after_price_change(previous)
        return result


class ProductProduct(models.Model):
    _inherit = 'product.product'

    minimum_price = fields.Float(
        string='Minimum Price',
        digits='Product Price',
        compute='_compute_minimum_price',
        help="This company's template minimum plus the variant extra price. "
             "A template minimum of zero means the variant has no floor in "
             "that company.",
    )

    @api.depends('product_tmpl_id.minimum_price', 'price_extra')
    @api.depends_context('company')
    def _compute_minimum_price(self):
        for product in self:
            product.minimum_price = product._d05_minimum_price_for(product.env.company)

    def _d05_minimum_price_for(self, company):
        self.ensure_one()
        company = company or self.env.company
        template_minimum = self.product_tmpl_id.sudo().with_company(company).minimum_price
        if not floor_is_active(self.env, template_minimum):
            return 0.0
        return template_minimum + (self.price_extra or 0.0)


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        # A new branch starts from the current sales price, same as install.
        # Products that already have a minimum in that company are skipped.
        populate_minimum_prices(self.env)
        return companies

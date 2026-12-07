# -*- coding: utf-8 -*-
from collections import defaultdict

from odoo import api, fields, models, _
from odoo.exceptions import UserError

# Receivable accounts only, matching Partner Ledger when Partner's is
# "Receivable Accounts" (accounting_pdf_reports result_selection = customer).
RECEIVABLE_ACCOUNT_TYPE = 'asset_receivable'


class D05CustomerOutstanding(models.TransientModel):
    """One row per commercial partner and branch (company).

    The balance is the Partner Ledger receivable total, not
    ``res.partner.outstanding_total``.

    Partner Ledger (Odoo Mates ``accounting_pdf_reports``, wizard defaults)
    sums ``debit - credit`` on posted journal items of non-deprecated
    receivable accounts. "Reconciled Entries" is ticked by default, so fully
    reconciled items stay in the sum; they net to zero. A payment that was
    posted and never reconciled is a credit on the receivable account and
    therefore reduces the balance. ``outstanding_total`` sums
    ``amount_residual_signed`` on unpaid customer invoices and credit notes,
    so that same payment is missing and the figure is higher.

    This model does not call ``accounting_pdf_reports``. The formula below is
    the same one the report uses (posted receivable ``debit - credit``), so a
    later change inside that module does not break this list. Compare a row
    with Partner Ledger for that company: Receivable Accounts, All Posted
    Entries, Reconciled Entries ticked, no start date, end date equal to the
    as-of date, every journal selected.

    Journal items store the commercial partner (Odoo sets
    ``account.move.line.partner_id`` from ``commercial_partner_id``). Rows are
    still grouped by commercial partner so a contact-level line, if one
    exists, rolls up to the same customer the ledger shows.

    Each ``res.company`` is a branch. Balances are in that company's currency
    and are not added across branches. Partner Ledger on a parent company also
    folds in child companies; this list keeps every company on its own row.
    D05 branches are separate companies, so the row matches the ledger when
    that branch is the active company. The report only reads companies
    ticked in the company switcher. Internal users cannot read any other
    ``res.company``, so the wizard must not default to every company on
    the user.

    Two extra filters, decided by Dominic on 30 Nov 2026, sit on top of that
    total. A row is kept only when the rounded balance is strictly greater
    than zero (a net credit is hidden) and the commercial partner has customer
    history in that company: a confirmed sale (``sale.order`` in ``sale`` or
    ``done``) or a posted customer invoice or credit note (``out_invoice`` /
    ``out_refund``). Quotations, drafts, and cancelled documents do not count.
    History is not cut off by the as-of date; the balance is.
    """

    _name = 'd05.customer.outstanding'
    _description = 'Customer Outstanding Balance'
    _order = 'partner_id, company_id'
    _rec_name = 'partner_id'

    partner_id = fields.Many2one(
        'res.partner', string='Customer', readonly=True, required=True,
    )
    customer_type = fields.Selection(
        related='partner_id.customer_type',
        string='Customer Type',
        readonly=True,
        store=True,
    )
    company_id = fields.Many2one(
        'res.company', string='Branch', readonly=True, required=True,
    )
    currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id',
    )
    balance = fields.Monetary(
        string='Outstanding Balance',
        currency_field='currency_id',
        readonly=True,
        help="Posted receivable journal items (debit minus credit) up to the "
             "as-of date, in the branch currency. Includes payments that were "
             "posted and not reconciled. Only a balance greater than zero is "
             "shown, and only for a commercial partner with a confirmed sale "
             "or a posted customer invoice or credit note in this branch.",
    )
    as_of_date = fields.Date(string='As of', readonly=True, required=True)

    @api.model
    def _companies_for_report(self, companies):
        """Branches asked for, limited to the companies ticked in the switcher.

        ``res.company`` for an internal user is limited to ``env.companies``
        (the ``allowed_company_ids`` context). Intersect on ids first so a
        company that is allowed on the user but not selected is never read.
        """
        selected = self.env.companies
        if companies:
            requested = set(companies.ids)
            companies = selected.filtered(lambda company: company.id in requested)
        else:
            companies = selected
        if not companies:
            raise UserError(_("Select a branch that is ticked in the company switcher."))
        return companies

    @api.model
    def _commercial_partner_map(self, partner_ids):
        """Map each partner id to its commercial partner id.

        ``base.res_partner_rule`` hides a contact whose ``company_id`` is a
        branch the user has not ticked: the company is not that branch and
        not a parent of it. The contact can still have receivable journal
        items, or a confirmed sale, in a branch that is ticked. Those
        documents stay readable, and the customer has to remain on that
        branch's row. They are not dropped.

        Reading ``commercial_partner_id`` in the user's environment raises
        ``AccessError`` and stops the whole report, including every other
        customer. Superuser is used only for this id-to-id map. Move lines,
        sales orders, and companies are read as the user, so a branch that
        is not ticked is still refused. Opening the contact is still
        blocked until that branch is ticked.
        """
        partners = self.env['res.partner'].sudo().browse(partner_ids)
        return {
            partner.id: partner.commercial_partner_id.id
            for partner in partners
        }

    @api.model
    def _partners_with_customer_history(self, companies):
        """Commercial partners who have sold or been invoiced in each company.

        A pair ``(commercial_partner_id, company_id)`` is included when that
        company has either:

        * a confirmed sale for the commercial partner (``sale.order`` state
          ``sale`` or ``done``; a sale on a contact counts for its commercial
          partner), or
        * a posted customer invoice or credit note (``out_invoice`` or
          ``out_refund``).

        Drafts, quotations, and cancelled documents are ignored. This is not
        limited to the as-of date.
        """
        company_ids = list(companies.ids)
        history = set()
        moves = self.env['account.move'].read_group(
            [
                ('state', '=', 'posted'),
                ('move_type', 'in', ('out_invoice', 'out_refund')),
                ('company_id', 'in', company_ids),
                ('commercial_partner_id', '!=', False),
            ],
            ['commercial_partner_id', 'company_id'],
            ['commercial_partner_id', 'company_id'],
            lazy=False,
        )
        for group in moves:
            partner = group.get('commercial_partner_id')
            company = group.get('company_id')
            if partner and company:
                history.add((partner[0], company[0]))

        orders = self.env['sale.order'].read_group(
            [
                ('state', 'in', ('sale', 'done')),
                ('company_id', 'in', company_ids),
                ('partner_id', '!=', False),
            ],
            ['partner_id', 'company_id'],
            ['partner_id', 'company_id'],
            lazy=False,
        )
        order_partner_ids = [
            group['partner_id'][0] for group in orders if group.get('partner_id')
        ]
        commercial_of = self._commercial_partner_map(order_partner_ids)
        for group in orders:
            partner = group.get('partner_id')
            company = group.get('company_id')
            if not partner or not company:
                continue
            history.add((commercial_of[partner[0]], company[0]))
        return history

    @api.model
    def _prepare_rows(self, as_of_date, companies):
        """Positive receivable balances for customers with history.

        :return: list of create-vals dicts (partner, company, balance, as-of)
        """
        if not as_of_date:
            raise UserError(_("Set the as-of date."))
        companies = self._companies_for_report(companies)
        # Stay inside the switcher. Do not add companies the user is allowed
        # to access but has not ticked; reading those raises AccessError.
        report = self.with_context(allowed_company_ids=list(companies.ids))
        companies = report.env['res.company'].browse(companies.ids)
        domain = [
            ('parent_state', '=', 'posted'),
            ('date', '<=', as_of_date),
            ('company_id', 'in', companies.ids),
            ('partner_id', '!=', False),
            ('account_id.account_type', '=', RECEIVABLE_ACCOUNT_TYPE),
            ('account_id.deprecated', '=', False),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        grouped = report.env['account.move.line'].read_group(
            domain,
            ['balance:sum'],
            ['partner_id', 'company_id'],
            lazy=False,
        )
        partner_ids = [
            group['partner_id'][0] for group in grouped if group.get('partner_id')
        ]
        commercial_of = report._commercial_partner_map(partner_ids)
        history = report._partners_with_customer_history(companies)
        totals = defaultdict(float)
        for group in grouped:
            partner = group.get('partner_id')
            company = group.get('company_id')
            if not partner or not company:
                continue
            key = (commercial_of[partner[0]], company[0])
            totals[key] += group.get('balance') or 0.0

        company_by_id = {company.id: company for company in companies}
        rows = []
        for (partner_id, company_id), balance in totals.items():
            company = company_by_id.get(company_id)
            if not company:
                continue
            rounded = company.currency_id.round(balance)
            # Strictly greater than zero in the branch currency. A net credit
            # (customer has paid more than was invoiced) is left out.
            if company.currency_id.compare_amounts(rounded, 0.0) <= 0:
                continue
            if (partner_id, company_id) not in history:
                continue
            rows.append({
                'partner_id': partner_id,
                'company_id': company_id,
                'balance': rounded,
                'as_of_date': as_of_date,
            })
        return rows


class D05CustomerOutstandingWizard(models.TransientModel):
    _name = 'd05.customer.outstanding.wizard'
    _description = 'Customer Outstanding Balances'

    as_of_date = fields.Date(
        string='As of',
        required=True,
        default=fields.Date.context_today,
        help="Journal items dated after this day are left out. Use the same "
             "day as Partner Ledger's End Date. The default is today.",
    )
    company_ids = fields.Many2many(
        'res.company',
        string='Branches',
        required=True,
        default=lambda self: self.env.companies,
        help="One row per customer per branch. Defaults to the companies "
             "ticked in the company switcher. A branch that is not ticked "
             "cannot be read and is not included.",
    )

    def action_view_balances(self):
        self.ensure_one()
        outstanding = self.env['d05.customer.outstanding']
        companies = outstanding._companies_for_report(self.company_ids)
        company_ids = list(companies.ids)
        # Subset of the switcher, never a company that is not ticked.
        report = outstanding.with_context(allowed_company_ids=company_ids)
        # Keep a single run on screen if the user clears the id filter.
        report.search([('create_uid', '=', self.env.uid)]).unlink()
        lines = report.create(report._prepare_rows(self.as_of_date, companies))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Customer Outstanding Balances'),
            'res_model': 'd05.customer.outstanding',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', lines.ids)],
            'context': {
                'create': False,
                'edit': False,
                'delete': False,
                'allowed_company_ids': company_ids,
            },
            'target': 'current',
        }

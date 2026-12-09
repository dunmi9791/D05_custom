# -*- coding: utf-8 -*-
from types import SimpleNamespace

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCustomerOutstanding(TransactionCase):
    """Partner-ledger outstanding balances.

    Run with ``--test-tags /D05_custom:TestCustomerOutstanding`` after the
    module is installed (the class is ``post_install``).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.as_of = fields.Date.to_date('2026-11-20')
        cls.later = fields.Date.to_date('2026-11-25')
        cls.north = cls._setup_branch('Outstanding North', 'N')
        cls.south = cls._setup_branch('Outstanding South', 'S')

        cls.cash_partner = cls._partner('Cash Open', 'cash')
        cls.credit_partner = cls._partner('Credit Open', 'credit')
        cls.settled_partner = cls._partner('Settled Unreconciled', 'cash')
        cls.both_partner = cls._partner('Two Branches', 'credit')
        cls.parent_partner = cls._partner('Household Parent', 'cash')
        cls.child_partner = cls.env['res.partner'].create({
            'name': 'Household Contact',
            'parent_id': cls.parent_partner.id,
            'type': 'contact',
        })
        cls.future_partner = cls._partner('Future Only', 'cash')
        cls.unapplied_partner = cls._partner('Unapplied Payment', 'cash')
        cls.payable_partner = cls._partner('Payable Only', 'cash')
        cls.draft_partner = cls._partner('Draft Only', 'cash')

        for partner in (
            cls.cash_partner, cls.credit_partner, cls.settled_partner,
            cls.both_partner, cls.parent_partner, cls.future_partner,
            cls.unapplied_partner, cls.draft_partner,
        ):
            cls._assign_receivable(partner, cls.north)
        cls._assign_receivable(cls.both_partner, cls.south)

        cls.cash_invoice = cls._invoice(cls.cash_partner, cls.north, 1000.0, '2026-11-01')
        cls.cash_payment = cls._payment(cls.cash_partner, cls.north, 400.0, '2026-11-02')
        cls._invoice(cls.credit_partner, cls.north, 250.0, '2026-11-01')
        cls.settled_invoice = cls._invoice(cls.settled_partner, cls.north, 500.0, '2026-11-01')
        cls._payment(cls.settled_partner, cls.north, 500.0, '2026-11-02')
        cls._invoice(cls.both_partner, cls.north, 100.0, '2026-11-01')
        cls._invoice(cls.both_partner, cls.south, 80.0, '2026-11-01')
        # Invoicing the contact posts the receivable on the commercial partner.
        cls._invoice(cls.child_partner, cls.north, 70.0, '2026-11-01')
        cls._invoice(cls.future_partner, cls.north, 40.0, '2026-11-25')
        cls._payment(cls.unapplied_partner, cls.north, 150.0, '2026-11-02')
        cls._invoice(cls.draft_partner, cls.north, 999.0, '2026-11-01', post=False)
        cls._payable_entry(cls.payable_partner, cls.north, 300.0, '2026-11-01')

    @classmethod
    def _setup_branch(cls, name, suffix):
        company = cls.env['res.company'].create({
            'name': name,
            'currency_id': cls.env.company.currency_id.id,
        })
        receivable = cls._account(company, 'Receivable %s' % suffix, 'TAR%s' % suffix, 'asset_receivable', True)
        income = cls._account(company, 'Income %s' % suffix, 'TIN%s' % suffix, 'income', False)
        outstanding = cls._account(company, 'Outstanding %s' % suffix, 'TOU%s' % suffix, 'asset_current', False)
        liquidity = cls._account(company, 'Bank %s' % suffix, 'TCS%s' % suffix, 'asset_cash', False)
        payable = cls._account(company, 'Payable %s' % suffix, 'TPA%s' % suffix, 'liability_payable', True)
        expense = cls._account(company, 'Expense %s' % suffix, 'TEX%s' % suffix, 'expense', False)
        company.write({
            'account_journal_payment_debit_account_id': outstanding.id,
            'account_journal_payment_credit_account_id': outstanding.id,
        })
        sale = cls.env['account.journal'].with_company(company).create({
            'name': 'Sales %s' % suffix,
            'code': 'TS%s' % suffix,
            'type': 'sale',
            'company_id': company.id,
            'default_account_id': income.id,
        })
        bank = cls.env['account.journal'].with_company(company).create({
            'name': 'Bank %s' % suffix,
            'code': 'TB%s' % suffix,
            'type': 'bank',
            'company_id': company.id,
            'default_account_id': liquidity.id,
        })
        for method in bank.inbound_payment_method_line_ids:
            if not method.payment_account_id:
                method.payment_account_id = outstanding
        misc = cls.env['account.journal'].with_company(company).create({
            'name': 'Misc %s' % suffix,
            'code': 'TG%s' % suffix,
            'type': 'general',
            'company_id': company.id,
        })
        return SimpleNamespace(
            company=company,
            receivable=receivable,
            income=income,
            payable=payable,
            expense=expense,
            sale_journal=sale,
            bank_journal=bank,
            misc_journal=misc,
        )

    @classmethod
    def _account(cls, company, name, code, account_type, reconcile):
        return cls.env['account.account'].create({
            'name': name,
            'code': code,
            'account_type': account_type,
            'reconcile': reconcile,
            'company_id': company.id,
        })

    @classmethod
    def _partner(cls, name, customer_type):
        partner = cls.env['res.partner'].create({
            'name': name,
            'company_type': 'company',
            'is_company': True,
        })
        if customer_type != 'cash':
            partner.customer_type = customer_type
        return partner

    @classmethod
    def _assign_receivable(cls, partner, branch):
        partner.with_company(branch.company).property_account_receivable_id = branch.receivable

    @classmethod
    def _invoice(cls, partner, branch, amount, invoice_date, post=True):
        move = cls.env['account.move'].with_company(branch.company).create({
            'move_type': 'out_invoice',
            'partner_id': partner.id,
            'invoice_date': invoice_date,
            'date': invoice_date,
            'company_id': branch.company.id,
            'journal_id': branch.sale_journal.id,
            'invoice_line_ids': [(0, 0, {
                'name': 'Goods',
                'quantity': 1.0,
                'price_unit': amount,
                'account_id': branch.income.id,
                'tax_ids': [(6, 0, [])],
            })],
        })
        if post:
            move.action_post()
            if branch.company.currency_id.compare_amounts(move.amount_total, amount):
                raise AssertionError(
                    'Invoice total %s != %s (unexpected tax or currency).' % (move.amount_total, amount)
                )
        return move

    @classmethod
    def _payment(cls, partner, branch, amount, payment_date):
        payment = cls.env['account.payment'].with_company(branch.company).create({
            'payment_type': 'inbound',
            'partner_type': 'customer',
            'partner_id': partner.id,
            'amount': amount,
            'date': payment_date,
            'journal_id': branch.bank_journal.id,
        })
        payment.action_post()
        receivable_lines = payment.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable'
        )
        credited = -sum(receivable_lines.mapped('balance'))
        if branch.company.currency_id.compare_amounts(credited, amount):
            raise AssertionError(
                'Payment credited receivable %s, expected %s.' % (credited, amount)
            )
        if payment.is_reconciled:
            raise AssertionError('Payment was reconciled; the test needs it open.')
        return payment

    @classmethod
    def _payable_entry(cls, partner, branch, amount, entry_date):
        move = cls.env['account.move'].with_company(branch.company).create({
            'move_type': 'entry',
            'partner_id': partner.id,
            'date': entry_date,
            'company_id': branch.company.id,
            'journal_id': branch.misc_journal.id,
            'line_ids': [
                (0, 0, {
                    'name': 'Payable',
                    'account_id': branch.payable.id,
                    'debit': 0.0,
                    'credit': amount,
                }),
                (0, 0, {
                    'name': 'Expense',
                    'account_id': branch.expense.id,
                    'debit': amount,
                    'credit': 0.0,
                }),
            ],
        })
        move.action_post()
        return move

    @classmethod
    def _receivable_entry(cls, partner, branch, amount, entry_date):
        """Posted misc entry that debits the receivable account. Not an invoice."""
        move = cls.env['account.move'].with_company(branch.company).create({
            'move_type': 'entry',
            'partner_id': partner.id,
            'date': entry_date,
            'company_id': branch.company.id,
            'journal_id': branch.misc_journal.id,
            'line_ids': [
                (0, 0, {
                    'name': 'Receivable',
                    'account_id': branch.receivable.id,
                    'debit': amount,
                    'credit': 0.0,
                }),
                (0, 0, {
                    'name': 'Income',
                    'account_id': branch.income.id,
                    'debit': 0.0,
                    'credit': amount,
                }),
            ],
        })
        move.action_post()
        return move

    @classmethod
    def _refund(cls, partner, branch, amount, invoice_date):
        move = cls.env['account.move'].with_company(branch.company).create({
            'move_type': 'out_refund',
            'partner_id': partner.id,
            'invoice_date': invoice_date,
            'date': invoice_date,
            'company_id': branch.company.id,
            'journal_id': branch.sale_journal.id,
            'invoice_line_ids': [(0, 0, {
                'name': 'Refund',
                'quantity': 1.0,
                'price_unit': amount,
                'account_id': branch.income.id,
                'tax_ids': [(6, 0, [])],
            })],
        })
        move.action_post()
        return move

    @classmethod
    def _sale_order(cls, partner, branch, amount, confirm=True):
        product = cls.env['product.product'].with_company(branch.company).create({
            'name': 'Outstanding service %s' % partner.id,
            'type': 'service',
            'list_price': amount,
            'sale_ok': True,
        })
        order = cls.env['sale.order'].with_company(branch.company).create({
            'partner_id': partner.id,
            'company_id': branch.company.id,
            'order_line': [(0, 0, {
                'product_id': product.id,
                'product_uom_qty': 1.0,
                'price_unit': amount,
            })],
        })
        if confirm:
            order.action_confirm()
            if order.state not in ('sale', 'done'):
                raise AssertionError('Sale did not confirm (state %s).' % order.state)
        return order

    def _rows(self, as_of=None, companies=None):
        as_of = as_of or self.as_of
        if companies is None:
            companies = self.north.company | self.south.company
        rows = self.env['d05.customer.outstanding']._prepare_rows(as_of, companies)
        return {(row['partner_id'], row['company_id']): row['balance'] for row in rows}

    def _assert_amount(self, company, actual, expected):
        self.assertEqual(
            company.currency_id.compare_amounts(actual, expected),
            0,
            '%s != %s' % (actual, expected),
        )

    def test_non_zero_filter(self):
        rows = self._rows()
        self.assertNotIn((self.settled_partner.id, self.north.company.id), rows)
        # The invoice is still unpaid because the matching payment was not reconciled.
        self._assert_amount(self.north.company, self.settled_invoice.amount_residual, 500.0)
        self._assert_amount(self.north.company, self.settled_partner.outstanding_total, 500.0)
        self.assertNotIn((self.draft_partner.id, self.north.company.id), rows)
        self.assertNotIn((self.future_partner.id, self.north.company.id), rows)
        self.assertNotIn((self.payable_partner.id, self.north.company.id), rows)
        # Payment only: negative, and no sale or invoice, so it is left out.
        self.assertNotIn((self.unapplied_partner.id, self.north.company.id), rows)
        self._assert_amount(
            self.north.company,
            rows[(self.cash_partner.id, self.north.company.id)],
            600.0,
        )

    def test_cash_and_credit_customers_both_appear(self):
        rows = self._rows()
        self.assertEqual(self.cash_partner.customer_type, 'cash')
        self.assertEqual(self.credit_partner.customer_type, 'credit')
        self._assert_amount(
            self.north.company,
            rows[(self.cash_partner.id, self.north.company.id)],
            600.0,
        )
        self._assert_amount(
            self.north.company,
            rows[(self.credit_partner.id, self.north.company.id)],
            250.0,
        )

    def test_split_by_company(self):
        rows = self._rows()
        self._assert_amount(
            self.north.company,
            rows[(self.both_partner.id, self.north.company.id)],
            100.0,
        )
        self._assert_amount(
            self.south.company,
            rows[(self.both_partner.id, self.south.company.id)],
            80.0,
        )
        partner_rows = [key for key in rows if key[0] == self.both_partner.id]
        self.assertEqual(len(partner_rows), 2)

    def test_unreconciled_payment_included_unlike_invoice_residual(self):
        """Ledger balance includes the open payment; the invoice residual does not."""
        self.assertEqual(self.cash_invoice.payment_state, 'not_paid')
        self.assertFalse(self.cash_payment.is_reconciled)
        self._assert_amount(self.north.company, self.cash_invoice.amount_residual_signed, 1000.0)
        self._assert_amount(self.north.company, self.cash_partner.outstanding_total, 1000.0)
        rows = self._rows(companies=self.north.company)
        self._assert_amount(
            self.north.company,
            rows[(self.cash_partner.id, self.north.company.id)],
            600.0,
        )

    def test_commercial_partner_rolls_up_contacts(self):
        rows = self._rows(companies=self.north.company)
        self.assertNotIn(self.child_partner.id, {partner_id for partner_id, _company in rows})
        self._assert_amount(
            self.north.company,
            rows[(self.parent_partner.id, self.north.company.id)],
            70.0,
        )

    def test_as_of_date(self):
        hidden = self._rows(as_of=self.as_of, companies=self.north.company)
        self.assertNotIn((self.future_partner.id, self.north.company.id), hidden)
        shown = self._rows(as_of=self.later, companies=self.north.company)
        self._assert_amount(
            self.north.company,
            shown[(self.future_partner.id, self.north.company.id)],
            40.0,
        )

    def test_access_rights(self):
        group = self.env.ref('D05_custom.group_customer_outstanding')
        self.assertFalse(group.implied_ids)
        menu = self.env.ref('D05_custom.menu_customer_outstanding')
        self.assertEqual(menu.groups_id, group)
        self.assertEqual(menu.parent_id, self.env.ref('account.menu_finance_reports'))
        action = self.env.ref('D05_custom.action_customer_outstanding_wizard')
        self.assertIn(group, action.groups_id)

        reader = self._make_user('outstanding_reader', [group.id])
        outsider = self._make_user('outstanding_outsider', [])

        Menu = self.env['ir.ui.menu']
        self.assertNotIn(menu.id, Menu.with_user(outsider)._visible_menu_ids())
        self.assertIn(menu.id, Menu.with_user(reader)._visible_menu_ids())

        with self.assertRaises(AccessError):
            self.env['d05.customer.outstanding'].with_user(outsider).check_access_rights('read')
        with self.assertRaises(AccessError):
            self.env['d05.customer.outstanding.wizard'].with_user(outsider).search([])

        wizard = self.env['d05.customer.outstanding.wizard'].with_user(reader).create({
            'as_of_date': self.as_of,
            'company_ids': [(6, 0, (self.north.company | self.south.company).ids)],
        })
        action_result = wizard.action_view_balances()
        self.assertFalse(action_result['context'].get('search_default_filter_credit'))
        self.assertNotIn('customer_type', str(action_result['domain']))
        lines = self.env['d05.customer.outstanding'].with_user(reader).search(action_result['domain'])
        cash_line = lines.filtered(
            lambda line: line.partner_id.id == self.cash_partner.id
            and line.company_id.id == self.north.company.id
        )
        self.assertEqual(len(cash_line), 1)
        self._assert_amount(self.north.company, cash_line.balance, 600.0)
        # The outsider cannot read the rows the reader just opened.
        with self.assertRaises(AccessError):
            cash_line.with_user(outsider).read(['balance'])

    def test_negative_balance_is_hidden(self):
        """An invoiced customer with a net credit is omitted even though the ledger is non-zero."""
        partner = self._partner('Overpaid', 'credit')
        self._assign_receivable(partner, self.north)
        self._invoice(partner, self.north, 100.0, '2026-11-01')
        payment = self._payment(partner, self.north, 250.0, '2026-11-02')
        self.assertFalse(payment.is_reconciled)
        rows = self._rows(companies=self.north.company)
        self.assertNotIn((partner.id, self.north.company.id), rows)

    def test_no_sale_or_invoice_is_hidden(self):
        """A positive receivable with no confirmed sale and no posted customer invoice is omitted."""
        partner = self._partner('Manual Only', 'cash')
        self._assign_receivable(partner, self.north)
        self._receivable_entry(partner, self.north, 80.0, '2026-11-01')
        rows = self._rows(companies=self.north.company)
        self.assertNotIn((partner.id, self.north.company.id), rows)

    def test_confirmed_sale_counts_without_invoice(self):
        partner = self._partner('Sale Only', 'cash')
        self._assign_receivable(partner, self.north)
        self._sale_order(partner, self.north, 25.0, confirm=True)
        self._receivable_entry(partner, self.north, 40.0, '2026-11-01')
        rows = self._rows(companies=self.north.company)
        self._assert_amount(
            self.north.company,
            rows[(partner.id, self.north.company.id)],
            40.0,
        )

    def test_posted_refund_counts_as_customer_history(self):
        partner = self._partner('Refund And Charge', 'credit')
        self._assign_receivable(partner, self.north)
        self._refund(partner, self.north, 20.0, '2026-11-01')
        self._receivable_entry(partner, self.north, 50.0, '2026-11-01')
        rows = self._rows(companies=self.north.company)
        self._assert_amount(
            self.north.company,
            rows[(partner.id, self.north.company.id)],
            30.0,
        )

    def test_draft_invoice_and_quotation_do_not_count(self):
        quoted = self._partner('Quotation Only', 'cash')
        drafted = self._partner('Draft Invoice Only', 'cash')
        self._assign_receivable(quoted, self.north)
        self._assign_receivable(drafted, self.north)
        self._sale_order(quoted, self.north, 25.0, confirm=False)
        self._invoice(drafted, self.north, 15.0, '2026-11-01', post=False)
        self._receivable_entry(quoted, self.north, 25.0, '2026-11-01')
        self._receivable_entry(drafted, self.north, 15.0, '2026-11-01')
        rows = self._rows(companies=self.north.company)
        self.assertNotIn((quoted.id, self.north.company.id), rows)
        self.assertNotIn((drafted.id, self.north.company.id), rows)

    def test_customer_history_is_per_company(self):
        partner = self._partner('Invoiced In One Branch', 'cash')
        self._assign_receivable(partner, self.north)
        self._assign_receivable(partner, self.south)
        self._invoice(partner, self.north, 100.0, '2026-11-01')
        self._receivable_entry(partner, self.south, 40.0, '2026-11-01')
        rows = self._rows()
        self._assert_amount(
            self.north.company,
            rows[(partner.id, self.north.company.id)],
            100.0,
        )
        self.assertNotIn((partner.id, self.south.company.id), rows)

    def test_wizard_defaults_to_the_one_selected_company(self):
        """A non-admin with several branches and one ticked can open the wizard."""
        self._assign_receivable(self.both_partner, self.south)
        reader = self._make_user('outstanding_one_branch', [
            self.env.ref('D05_custom.group_customer_outstanding').id,
        ], self.north.company | self.south.company)
        self.assertFalse(reader.has_group('base.group_erp_manager'))
        self.assertFalse(reader.has_group('base.group_system'))
        switcher = {'allowed_company_ids': [self.north.company.id]}
        Wizard = self.env['d05.customer.outstanding.wizard'].with_user(reader).with_context(**switcher)

        with self.assertRaises(AccessError):
            self.south.company.with_user(reader).with_context(**switcher).read(['name'])

        defaults = Wizard.default_get(['as_of_date', 'company_ids'])
        self.assertEqual(defaults['company_ids'], [(6, 0, [self.north.company.id])])
        fresh = Wizard.new({})
        self.assertEqual(fresh.company_ids.ids, [self.north.company.id])
        self.assertEqual(fresh.company_ids.name, self.north.company.name)

        # Asking for an unticked branch must not read that company.
        rows = self.env['d05.customer.outstanding'].with_user(reader).with_context(**switcher)._prepare_rows(
            self.as_of, self.north.company | self.south.company,
        )
        self.assertTrue(rows)
        self.assertTrue(all(row['company_id'] == self.north.company.id for row in rows))

        wizard = Wizard.create({
            'as_of_date': self.as_of,
            'company_ids': defaults['company_ids'],
        })
        action = wizard.action_view_balances()
        self.assertEqual(action['context']['allowed_company_ids'], [self.north.company.id])
        lines = self.env['d05.customer.outstanding'].with_user(reader).with_context(
            allowed_company_ids=action['context']['allowed_company_ids'],
        ).search(action['domain'])
        self.assertTrue(lines)
        self.assertEqual(set(lines.mapped('company_id').ids), {self.north.company.id})
        cash_line = lines.filtered(lambda line: line.partner_id.id == self.cash_partner.id)
        self.assertEqual(len(cash_line), 1)
        self._assert_amount(self.north.company, cash_line.balance, 600.0)
        self.assertFalse(lines.filtered(lambda line: line.company_id == self.south.company))

    def test_two_of_three_selected_companies(self):
        east = self._setup_branch('Outstanding East', 'E')
        partner = self._partner('East Customer', 'cash')
        self._assign_receivable(partner, east)
        self._invoice(partner, east, 33.0, '2026-11-01')
        allowed = self.north.company | self.south.company | east.company
        reader = self._make_user('outstanding_two_branches', [
            self.env.ref('D05_custom.group_customer_outstanding').id,
        ], allowed)
        self.assertFalse(reader.has_group('base.group_erp_manager'))
        switcher = {'allowed_company_ids': [self.north.company.id, self.south.company.id]}
        Wizard = self.env['d05.customer.outstanding.wizard'].with_user(reader).with_context(**switcher)

        with self.assertRaises(AccessError):
            east.company.with_user(reader).with_context(**switcher).read(['name'])

        defaults = Wizard.default_get(['company_ids'])
        self.assertEqual(
            set(defaults['company_ids'][0][2]),
            {self.north.company.id, self.south.company.id},
        )
        fresh = Wizard.new({})
        self.assertEqual(set(fresh.company_ids.ids), {self.north.company.id, self.south.company.id})
        fresh.company_ids.mapped('name')

        wizard = Wizard.create({
            'as_of_date': self.as_of,
            'company_ids': defaults['company_ids'],
        })
        action = wizard.action_view_balances()
        self.assertEqual(
            set(action['context']['allowed_company_ids']),
            {self.north.company.id, self.south.company.id},
        )
        lines = self.env['d05.customer.outstanding'].with_user(reader).with_context(
            allowed_company_ids=action['context']['allowed_company_ids'],
        ).search(action['domain'])
        companies = set(lines.mapped('company_id').ids)
        self.assertIn(self.north.company.id, companies)
        self.assertIn(self.south.company.id, companies)
        self.assertNotIn(east.company.id, companies)
        self.assertFalse(lines.filtered(lambda line: line.partner_id.id == partner.id))

    def test_partner_owned_by_unticked_branch_still_listed(self):
        """A South-owned customer with a North invoice still appears for North.

        ``base.res_partner_rule`` hides the contact when only North is ticked.
        The receivable lines are on North, so the row must still be built.
        """
        partner = self._partner('Owned By South', 'credit')
        self._assign_receivable(partner, self.north)
        self._invoice(partner, self.north, 175.0, '2026-11-01')
        partner.company_id = self.south.company

        reader = self._north_only_user('outstanding_other_branch')
        switcher = {'allowed_company_ids': [self.north.company.id]}
        as_reader = partner.with_user(reader).with_context(**switcher)
        with self.assertRaises(AccessError):
            as_reader.read(['name'])

        Wizard = self.env['d05.customer.outstanding.wizard'].with_user(reader).with_context(**switcher)
        wizard = Wizard.create({
            'as_of_date': self.as_of,
            'company_ids': [(6, 0, [self.north.company.id])],
        })
        action = wizard.action_view_balances()
        lines = self.env['d05.customer.outstanding'].with_user(reader).with_context(**switcher).search(
            action['domain'],
        )
        row = lines.filtered(
            lambda line: line.partner_id.id == partner.id
            and line.company_id.id == self.north.company.id
        )
        self.assertEqual(len(row), 1)
        self._assert_amount(self.north.company, row.balance, 175.0)
        data = row.read(['partner_id', 'customer_type', 'balance'])[0]
        self.assertEqual(data['partner_id'][0], partner.id)
        self.assertEqual(data['customer_type'], 'credit')
        self._assert_amount(self.north.company, data['balance'], 175.0)

        rows = self.env['d05.customer.outstanding'].with_user(reader).with_context(**switcher)._prepare_rows(
            self.as_of, self.north.company,
        )
        match = [
            item for item in rows
            if item['partner_id'] == partner.id and item['company_id'] == self.north.company.id
        ]
        self.assertEqual(len(match), 1)
        self._assert_amount(self.north.company, match[0]['balance'], 175.0)

    def test_sale_history_for_contact_owned_by_unticked_branch(self):
        """A confirmed North sale on a South-owned contact still counts.

        The commercial partner is shared, so the user can read it. The sale
        is on the contact, which the company rule hides. History has to map
        that contact to the commercial partner or the North balance is dropped.
        """
        parent = self._partner('South Household', 'cash')
        contact = self.env['res.partner'].create({
            'name': 'South Household Contact',
            'parent_id': parent.id,
            'type': 'contact',
        })
        self._assign_receivable(parent, self.north)
        self._sale_order(contact, self.north, 25.0, confirm=True)
        self._receivable_entry(parent, self.north, 40.0, '2026-11-01')
        contact.company_id = self.south.company
        self.assertFalse(parent.company_id)
        self.assertEqual(contact.commercial_partner_id, parent)

        reader = self._north_only_user('outstanding_sale_history')
        switcher = {'allowed_company_ids': [self.north.company.id]}
        env = self.env(user=reader.id, context=switcher)
        env['res.partner'].browse(parent.id).read(['name'])
        with self.assertRaises(AccessError):
            env['res.partner'].browse(contact.id).read(['name'])

        rows = env['d05.customer.outstanding']._prepare_rows(self.as_of, self.north.company)
        match = [
            item for item in rows
            if item['partner_id'] == parent.id and item['company_id'] == self.north.company.id
        ]
        self.assertEqual(len(match), 1)
        self._assert_amount(self.north.company, match[0]['balance'], 40.0)
        self.assertFalse([
            item for item in rows if item['partner_id'] == contact.id
        ])

        wizard = env['d05.customer.outstanding.wizard'].create({
            'as_of_date': self.as_of,
            'company_ids': [(6, 0, [self.north.company.id])],
        })
        action = wizard.action_view_balances()
        lines = env['d05.customer.outstanding'].search(action['domain'])
        row = lines.filtered(lambda line: line.partner_id.id == parent.id)
        self.assertEqual(len(row), 1)
        self._assert_amount(self.north.company, row.balance, 40.0)
        row.read(['partner_id', 'customer_type', 'balance'])

    def test_hidden_zero_balance_does_not_block_other_rows(self):
        """A settled South-owned contact must not abort the North report.

        The ledger nets to zero, so this contact is not a row. They are still
        in the grouped receivable lines. Browsing them used to raise before
        the zero balance was filtered out, and every other North customer
        disappeared with them.
        """
        hidden = self._partner('South Settled', 'cash')
        self._assign_receivable(hidden, self.north)
        self._invoice(hidden, self.north, 220.0, '2026-11-01')
        self._payment(hidden, self.north, 220.0, '2026-11-02')
        hidden.company_id = self.south.company

        reader = self._north_only_user('outstanding_zero_hidden')
        switcher = {'allowed_company_ids': [self.north.company.id]}
        with self.assertRaises(AccessError):
            hidden.with_user(reader).with_context(**switcher).read(['name'])

        Wizard = self.env['d05.customer.outstanding.wizard'].with_user(reader).with_context(**switcher)
        wizard = Wizard.create({
            'as_of_date': self.as_of,
            'company_ids': [(6, 0, [self.north.company.id])],
        })
        action = wizard.action_view_balances()
        lines = self.env['d05.customer.outstanding'].with_user(reader).with_context(**switcher).search(
            action['domain'],
        )
        self.assertFalse(lines.filtered(lambda line: line.partner_id.id == hidden.id))
        cash = lines.filtered(
            lambda line: line.partner_id.id == self.cash_partner.id
            and line.company_id.id == self.north.company.id
        )
        self.assertEqual(len(cash), 1)
        self._assert_amount(self.north.company, cash.balance, 600.0)
        cash.read(['partner_id', 'customer_type', 'balance'])

        rows = self.env['d05.customer.outstanding'].with_user(reader).with_context(**switcher)._prepare_rows(
            self.as_of, self.north.company,
        )
        keys = {(row['partner_id'], row['company_id']) for row in rows}
        self.assertNotIn((hidden.id, self.north.company.id), keys)
        self.assertIn((self.cash_partner.id, self.north.company.id), keys)

    def test_delivery_validation_uses_stored_customer_type(self):
        """Validating a delivery must not read the partner's customer type.

        The sale stores customer_type. The contact belongs to South and the
        clerk has only North ticked, so partner_id.customer_type raises.
        The order is invoiced and unpaid, so validation stops on the payment
        check once the stored type has been read.
        """
        partner = self._partner('Deliver South', 'cash')
        self._assign_receivable(partner, self.north)
        product = self.env['product.product'].with_company(self.north.company).create({
            'name': 'Deliverable goods',
            'type': 'consu',
            'list_price': 50.0,
            'sale_ok': True,
            'taxes_id': [(6, 0, [])],
        })
        product.with_company(self.north.company).property_account_income_id = self.north.income
        order = self.env['sale.order'].with_company(self.north.company).create({
            'partner_id': partner.id,
            'company_id': self.north.company.id,
            'order_line': [(0, 0, {
                'product_id': product.id,
                'product_uom_qty': 1.0,
                'price_unit': 50.0,
            })],
        })
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        picking = order.picking_ids
        self.assertEqual(len(picking), 1)
        self.assertEqual(picking.picking_type_id.code, 'outgoing')
        invoices = order._create_invoices()
        invoices.action_post()
        self.assertEqual(order.invoice_status, 'invoiced')
        self.assertTrue(invoices)
        self.assertNotIn(invoices.payment_state, ('paid', 'in_payment'))
        self.assertEqual(order.customer_type, 'cash')
        partner.company_id = self.south.company

        clerk = self._north_only_user('delivery_clerk', [
            self.env.ref('stock.group_stock_user').id,
        ])
        switcher = {'allowed_company_ids': [self.north.company.id]}
        with self.assertRaises(AccessError):
            partner.with_user(clerk).with_context(**switcher).read(['name'])
        with self.assertRaises(UserError) as caught:
            picking.with_user(clerk).with_context(**switcher).button_validate()
        self.assertIn('not fully paid', str(caught.exception))

    def test_docket_print_uses_this_branch_only(self):
        """Other branches' invoices do not use up this branch's credit limit.

        The figures follow helpdesk HD-2026-00036: Rukuba Road is under its
        own limit, Katyen Stores owes enough that the two branches together
        are over Rukuba's limit. Printing the Rukuba docket is allowed.
        ``outstanding_total`` still adds both branches.
        """
        self.assertTrue(self.env['res.partner']._fields['credit_limit'].company_dependent)
        partner = self._partner('Rukuba And Katyen', 'credit')
        self._assign_receivable(partner, self.north)
        self._assign_receivable(partner, self.south)
        self._set_branch_limit(partner, self.north.company, 25000000.0)
        self._set_branch_limit(partner, self.south.company, 50000000.0)
        self._assert_amount(
            self.north.company,
            partner.with_company(self.north.company).credit_limit,
            25000000.0,
        )
        self._assert_amount(
            self.south.company,
            partner.with_company(self.south.company).credit_limit,
            50000000.0,
        )

        order = self._printable_credit_order(partner, self.north, 21148554.20)
        self._invoice(partner, self.south, 14000000.0, '2026-11-01')
        branch_debt = partner._outstanding_for_company(self.north.company)
        other_debt = partner._outstanding_for_company(self.south.company)
        self._assert_amount(self.north.company, branch_debt, 21148554.20)
        self._assert_amount(self.south.company, other_debt, 14000000.0)
        self._assert_amount(self.north.company, partner.outstanding_total, 35148554.20)
        self.assertGreaterEqual(partner.outstanding_total, partner.with_company(self.north.company).credit_limit)
        self.assertLess(branch_debt, partner.with_company(self.north.company).credit_limit)

        action = self._print_docket(order)
        self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

    def test_docket_print_blocked_on_this_branch_limit(self):
        """At or over this branch's own debt, printing stops and names that branch."""
        partner = self._partner('Rukuba Over Limit', 'credit')
        self._assign_receivable(partner, self.north)
        self._assign_receivable(partner, self.south)
        limit = 25000000.0
        self._set_branch_limit(partner, self.north.company, limit)
        order = self._printable_credit_order(partner, self.north, limit)
        self._invoice(partner, self.south, 14000000.0, '2026-11-01')

        branch_debt = partner._outstanding_for_company(self.north.company)
        self._assert_amount(self.north.company, branch_debt, limit)
        self.assertGreaterEqual(branch_debt, limit)
        self._assert_amount(self.north.company, partner.outstanding_total, limit + 14000000.0)

        with self.assertRaises(UserError) as caught:
            self._print_docket(order)
        message = str(caught.exception)
        self.assertIn('not below their credit limit', message)
        self.assertIn(self.north.company.display_name, message)
        self.assertIn('%.2f' % branch_debt, message)
        self.assertIn('%.2f' % limit, message)
        self.assertNotIn('%.2f' % partner.outstanding_total, message)
        self.assertNotIn(self.south.company.display_name, message)

    def test_docket_print_zero_and_unset_limit_stay_open(self):
        """A missing limit and an explicit zero still mean no limit."""
        unset = self._partner('No Limit Set', 'credit')
        zero = self._partner('Zero Limit', 'credit')
        for partner in (unset, zero):
            self._assign_receivable(partner, self.north)
            self._assign_receivable(partner, self.south)
        self._set_branch_limit(zero, self.north.company, 0.0)
        self._assert_amount(self.north.company, unset.with_company(self.north.company).credit_limit, 0.0)
        self._assert_amount(self.north.company, zero.with_company(self.north.company).credit_limit, 0.0)

        unset_order = self._printable_credit_order(unset, self.north, 400.0)
        zero_order = self._printable_credit_order(zero, self.north, 400.0)
        self._invoice(unset, self.south, 5000.0, '2026-11-01')
        self._invoice(zero, self.south, 5000.0, '2026-11-01')
        self.assertGreater(unset.outstanding_total, 0.0)
        self.assertGreater(zero.outstanding_total, 0.0)

        for order in (unset_order, zero_order):
            action = self._print_docket(order)
            self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

        # The same zero is what skips the check. A positive limit still blocks.
        self._set_branch_limit(zero, self.north.company, 100.0)
        with self.assertRaises(UserError) as caught:
            self._print_docket(zero_order)
        self.assertIn('%.2f' % zero._outstanding_for_company(self.north.company), str(caught.exception))
        self.assertIn(self.north.company.display_name, str(caught.exception))

    def test_branch_outstanding_nets_credit_notes(self):
        """A credit note in this branch reduces the figure the docket check uses."""
        partner = self._partner('Refunded In Branch', 'credit')
        self._assign_receivable(partner, self.north)
        self._assign_receivable(partner, self.south)
        self._set_branch_limit(partner, self.north.company, 400.0)
        order = self._printable_credit_order(partner, self.north, 500.0)
        self._refund(partner, self.north, 150.0, '2026-11-02')
        self._invoice(partner, self.south, 5000.0, '2026-11-01')

        self._assert_amount(self.north.company, partner._outstanding_for_company(self.north.company), 350.0)
        self._assert_amount(self.south.company, partner._outstanding_for_company(self.south.company), 5000.0)
        self._assert_amount(self.north.company, partner.outstanding_total, 5350.0)
        action = self._print_docket(order)
        self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

        self._invoice(partner, self.north, 50.0, '2026-11-03')
        self._assert_amount(self.north.company, partner._outstanding_for_company(self.north.company), 400.0)
        with self.assertRaises(UserError) as caught:
            self._print_docket(order)
        message = str(caught.exception)
        self.assertIn('400.00', message)
        self.assertNotIn('5400.00', message)

    def test_branch_outstanding_rolls_up_contacts(self):
        """Invoices on a contact count towards the commercial partner in that branch."""
        parent = self._partner('Credit Household', 'credit')
        contact = self.env['res.partner'].create({
            'name': 'Credit Household Contact',
            'parent_id': parent.id,
            'type': 'contact',
        })
        self._assign_receivable(parent, self.north)
        self._assign_receivable(parent, self.south)
        self._set_branch_limit(parent, self.north.company, 1000.0)
        self._invoice(contact, self.north, 300.0, '2026-11-01')
        order = self._printable_credit_order(parent, self.north, 200.0)
        self._invoice(parent, self.south, 4000.0, '2026-11-01')

        self._assert_amount(self.north.company, parent._outstanding_for_company(self.north.company), 500.0)
        self._assert_amount(self.north.company, contact._outstanding_for_company(self.north.company), 500.0)
        self._assert_amount(self.north.company, parent.outstanding_total, 4500.0)
        action = self._print_docket(order)
        self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

    def test_docket_limit_follows_the_order_branch_not_the_active_one(self):
        """The limit is the order company's, even when another branch is active."""
        partner = self._partner('Active Company Differs', 'credit')
        self._assign_receivable(partner, self.north)
        self._assign_receivable(partner, self.south)
        self._set_branch_limit(partner, self.north.company, 5000.0)
        self._set_branch_limit(partner, self.south.company, 10.0)
        order = self._printable_credit_order(partner, self.north, 400.0)
        self.assertEqual(order.company_id, self.north.company)

        action = self._print_docket(order.with_company(self.south.company))
        self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

        blocked = self._partner('Order Branch Is Tight', 'credit')
        self._assign_receivable(blocked, self.north)
        self._set_branch_limit(blocked, self.north.company, 100.0)
        self._set_branch_limit(blocked, self.south.company, 99999.0)
        blocked_order = self._printable_credit_order(blocked, self.north, 400.0)
        with self.assertRaises(UserError) as caught:
            self._print_docket(blocked_order.with_company(self.south.company))
        message = str(caught.exception)
        self.assertIn(self.north.company.display_name, message)
        self.assertIn('400.00', message)
        self.assertIn('100.00', message)
        self.assertNotIn('99999.00', message)
        self.assertNotIn(self.south.company.display_name, message)

    def test_branch_user_prints_when_other_branch_would_have_blocked(self):
        """A clerk ticked on both branches, and one ticked on this branch only.

        Both can print. The partner on the second case belongs to the other
        branch, which the company rule hides. The check must not raise
        AccessError, and must not count that branch's invoices.
        """
        partner = self._partner('Visible In Both', 'credit')
        self._assign_receivable(partner, self.north)
        self._assign_receivable(partner, self.south)
        self._set_branch_limit(partner, self.north.company, 1000.0)
        order = self._printable_credit_order(partner, self.north, 400.0)
        self._invoice(partner, self.south, 5000.0, '2026-11-01')
        self._assert_amount(self.north.company, partner.outstanding_total, 5400.0)

        both = self._make_user('docket_both_branches', [
            self.env.ref('sales_team.group_sale_salesman_all_leads').id,
        ], self.north.company | self.south.company)
        switcher = [self.north.company.id, self.south.company.id]
        as_both = partner.with_user(both).with_context(allowed_company_ids=switcher)
        self._assert_amount(self.north.company, as_both.outstanding_total, 5400.0)
        self._assert_amount(self.north.company, as_both._outstanding_for_company(self.north.company), 400.0)
        action = self._print_docket(order, user=both, allowed_company_ids=switcher)
        self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

        hidden = self._partner('Owned By Other Branch', 'credit')
        self._assign_receivable(hidden, self.north)
        self._assign_receivable(hidden, self.south)
        self._set_branch_limit(hidden, self.north.company, 1000.0)
        hidden_order = self._printable_credit_order(hidden, self.north, 400.0)
        self._invoice(hidden, self.south, 5000.0, '2026-11-01')
        hidden.company_id = self.south.company

        clerk = self._make_user('docket_one_branch', [
            self.env.ref('sales_team.group_sale_salesman_all_leads').id,
        ], self.north.company)
        north_only = {'allowed_company_ids': [self.north.company.id]}
        with self.assertRaises(AccessError):
            hidden.with_user(clerk).with_context(**north_only).read(['name'])
        action = self._print_docket(hidden_order, user=clerk, allowed_company_ids=north_only['allowed_company_ids'])
        self.assertEqual(action.get('report_name'), 'D05_custom.report_sale_order_document')

    def _set_branch_limit(self, partner, company, amount):
        partner.with_company(company).sudo().credit_limit = amount

    def _printable_credit_order(self, partner, branch, amount):
        partner.customer_type = 'credit'
        self._assign_receivable(partner, branch)
        product = self.env['product.product'].with_company(branch.company).create({
            'name': 'Docket %s %s' % (partner.id, branch.company.id),
            'type': 'service',
            'list_price': amount,
            'sale_ok': True,
            'invoice_policy': 'order',
            'taxes_id': [(6, 0, [])],
        })
        product.with_company(branch.company).property_account_income_id = branch.income
        order = self.env['sale.order'].with_company(branch.company).create({
            'partner_id': partner.id,
            'company_id': branch.company.id,
            'order_line': [(0, 0, {
                'product_id': product.id,
                'product_uom_qty': 1.0,
                'price_unit': amount,
            })],
        })
        order.action_confirm()
        self.assertEqual(order.customer_type, 'credit')
        invoices = order._create_invoices()
        self.assertTrue(invoices)
        invoices.action_post()
        self.assertEqual(set(invoices.mapped('state')), {'posted'})
        self._assert_amount(branch.company, sum(invoices.mapped('amount_total')), amount)
        return order

    def _print_docket(self, order, user=None, allowed_company_ids=None):
        target = order.with_context(discard_logo_check=True)
        if user is not None:
            target = target.with_user(user)
        if allowed_company_ids is not None:
            target = target.with_context(allowed_company_ids=list(allowed_company_ids))
        return target.action_print_sales_docket()

    def _north_only_user(self, login, extra_group_ids=None):
        if extra_group_ids is None:
            extra_group_ids = [self.env.ref('D05_custom.group_customer_outstanding').id]
        user = self._make_user(login, extra_group_ids, self.north.company)
        self.assertEqual(user.company_ids, self.north.company)
        self.assertEqual(user.company_id, self.north.company)
        self.assertFalse(user.has_group('base.group_system'))
        self.assertFalse(user.has_group('base.group_erp_manager'))
        return user

    def _make_user(self, login, extra_group_ids, companies=None):
        if companies is None:
            companies = self.north.company | self.south.company
        groups = [
            self.env.ref('base.group_user').id,
            self.env.ref('account.group_account_readonly').id,
            *extra_group_ids,
        ]
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login,
            'login': login,
            'email': '%s@example.com' % login,
            'company_id': companies[0].id,
            'company_ids': [(6, 0, companies.ids)],
            'groups_id': [(6, 0, groups)],
        })

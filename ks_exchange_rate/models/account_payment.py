# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class AccountPayment(models.Model):
    """Extend account.payment to add exchanged amount calculation based on exchange rate"""
    _inherit = 'account.payment'

    is_exchange = fields.Boolean(
        string='Apply Manual Currency',
        help='allows users to manually apply an exchange rate',
    )
    rate = fields.Float(
        string='Exchange Rate',
        help='1 [foreign currency] = X [company currency]. Example: 1 USD = 100 INR → enter 100',
        default=0.0,
    )
    exchanged_amount = fields.Monetary(
        string='Exchanged Currency Amount',
        compute='_compute_exchanged_amount',
        inverse='_inverse_exchanged_amount',
        store=True,
        readonly=False,
        currency_field='company_currency_id',
        help='Calculated as: Total Amount × Exchange Rate. '
             'Example: If total is 200 USD and rate is 50 (1 USD = 50 INR), then exchanged currency amount = 200 × 50 = 10,000 INR',
    )

    @api.onchange('company_currency_id', 'currency_id')
    def _onchange_different_currency(self):
        """ When the Currency is changed back to company currency, the boolean field is disabled """
        for order in self:
            if order.company_currency_id == order.currency_id:
                if order.is_exchange:
                    order.is_exchange = False

    @api.onchange('is_exchange')
    def _onchange_is_exchange(self):
        if not self.is_exchange or not self.rate:
            self._fetch_rate_from_currency()

    @api.onchange('currency_id')
    def _onchange_currency_id_fetch_rate(self):
        self._fetch_rate_from_currency()

    @api.onchange('date')
    def _onchange_date_fetch_rate(self):
        if not self.is_exchange:
            self._fetch_rate_from_currency()

    def _get_effective_rate(self):
        """Return manual exchange rate when set, otherwise the currency conversion rate."""
        self.ensure_one()
        if not self.currency_id or not self.company_currency_id or self.currency_id == self.company_currency_id:
            return 0.0
        if self.rate and self.rate > 0:
            return self.rate
        try:
            return self.env['res.currency']._get_conversion_rate(
                from_currency=self.currency_id,
                to_currency=self.company_currency_id,
                company=self.company_id,
                date=self.date or fields.Date.context_today(self),
            )
        except Exception:
            return 0.0

    def _fetch_rate_from_currency(self):
        if self.currency_id and self.company_currency_id and self.currency_id != self.company_currency_id:
            try:
                self.rate = self.env['res.currency']._get_conversion_rate(
                    from_currency=self.currency_id,
                    to_currency=self.company_currency_id,
                    company=self.company_id,
                    date=self.date or fields.Date.context_today(self),
                )
            except Exception:
                self.rate = 0.0
        else:
            self.rate = 0.0

    def _reverse_calculate_amount_from_exchanged(self):
        """Reverse-calculate payment `amount` in `currency_id` from `exchanged_amount`."""
        self.ensure_one()
        if not self.currency_id or not self.company_currency_id or self.currency_id == self.company_currency_id:
            return
        if self.exchanged_amount and self.exchanged_amount < 0:
            raise ValidationError(_('Exchanged Currency Amount cannot be negative.'))
        effective_rate = self._get_effective_rate()
        if effective_rate <= 0:
            return
        if not self.rate or self.rate <= 0:
            self.rate = effective_rate
        new_amount = self.currency_id.round(self.exchanged_amount / effective_rate) if self.exchanged_amount else 0.0
        if self.currency_id.compare_amounts(self.amount, new_amount) != 0:
            self.amount = new_amount

    @api.onchange('exchanged_amount')
    def _onchange_exchanged_amount(self):
        """Reverse-calculate payment amount when user edits Exchanged Currency Amount."""
        for record in self:
            if not record.currency_id or not record.company_currency_id or record.currency_id == record.company_currency_id:
                continue
            if record.exchanged_amount and record.exchanged_amount < 0:
                return {
                    'warning': {
                        'title': _('Invalid Amount'),
                        'message': _('Exchanged Currency Amount cannot be negative.'),
                    }
                }
            # Protect exchanged_amount so updating `amount` does not snap the user's input back via compute.
            with self.env.protecting([self._fields['exchanged_amount']], record):
                record._reverse_calculate_amount_from_exchanged()

    @api.depends('amount', 'rate', 'currency_id', 'company_currency_id', 'date')
    def _compute_exchanged_amount(self):
        """Calculate exchanged amount based on total amount and exchange rate."""
        for record in self:
            exchanged_amount = 0.0
            effective_rate = record._get_effective_rate()
            if (
                record.currency_id
                and record.company_currency_id
                and record.currency_id != record.company_currency_id
                and effective_rate > 0
                and record.amount
            ):
                exchanged_amount = record.company_currency_id.round(record.amount * effective_rate)
            record.exchanged_amount = exchanged_amount

    def _inverse_exchanged_amount(self):
        """Reverse-calculate payment amount when exchanged_amount is written directly."""
        for record in self:
            if not record.currency_id or not record.company_currency_id or record.currency_id == record.company_currency_id:
                continue
            effective_rate = record._get_effective_rate()
            if effective_rate <= 0:
                continue
            computed_exchanged = record.company_currency_id.round(record.amount * effective_rate)
            if record.company_currency_id.compare_amounts(record.exchanged_amount, computed_exchanged) == 0:
                continue
            record._reverse_calculate_amount_from_exchanged()

    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        """Post foreign-currency payments in company currency using `exchanged_amount`.

        When the payment currency matches the company currency (e.g. AED), standard
        `amount` posting is used. When in a foreign currency (e.g. USD), pass
        `exchanged_amount` as `force_balance` so the posted Debit/Credit matches
        Exchanged Currency Amount in company currency.
        """
        self.ensure_one()
        if (
            force_balance is None
            and not write_off_line_vals
            and self.currency_id
            and self.company_currency_id
            and self.currency_id != self.company_currency_id
            and not self.currency_id.is_zero(self.amount)
            and not self.company_currency_id.is_zero(self.exchanged_amount)
        ):
            force_balance = self.exchanged_amount
        return super()._prepare_move_lines_per_type(
            write_off_line_vals=write_off_line_vals,
            force_balance=force_balance,
        )

    @api.model
    def _get_trigger_fields_to_synchronize(self):
        return (
            *super()._get_trigger_fields_to_synchronize(),
            'exchanged_amount',
            'rate',
            'is_exchange',
        )

    @api.depends('exchanged_amount')
    def _compute_amount_company_currency_signed(self):
        super()._compute_amount_company_currency_signed()
        for payment in self:
            if (
                not payment.move_id
                and payment.currency_id
                and payment.company_currency_id
                and payment.currency_id != payment.company_currency_id
                and not payment.company_currency_id.is_zero(payment.exchanged_amount)
            ):
                payment.amount_company_currency_signed = (
                    -payment.exchanged_amount if payment.payment_type == 'outbound' else payment.exchanged_amount
                )


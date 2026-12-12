from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class ReadyMixContract(models.Model):
    _name = "ready.mix.contract"
    _description = "Ready-Mix Contract"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_start desc, id desc"

    name = fields.Char(
        string="Contract Reference",
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _("New"),
        tracking=True,
    )
    partner_id = fields.Many2one(
        "res.partner", string="Customer", required=True, tracking=True
    )
    project_name = fields.Char(string="Project / Site", required=True, tracking=True)
    delivery_address_id = fields.Many2one(
        "res.partner",
        string="Delivery Address",
        domain="[('parent_id', '=', partner_id)]",
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="company_id.currency_id",
        store=True,
    )
    date_start = fields.Date(string="Start Date", required=True, tracking=True)
    date_end = fields.Date(string="End Date", required=True, tracking=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("confirmed", "Confirmed"),
            ("delivered", "In Progress"),
            ("closed", "Closed"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        required=True,
        tracking=True,
    )
    user_id = fields.Many2one(
        "res.users",
        string="Salesperson",
        default=lambda self: self.env.user,
        required=True,
        tracking=True,
    )
    line_ids = fields.One2many(
        "ready.mix.contract.line", "contract_id", string="Contract Items"
    )
    ticket_ids = fields.One2many(
        "ready.mix.delivery.ticket", "contract_id", string="Delivery Tickets"
    )
    sale_order_id = fields.Many2one("sale.order", string="Sales Order", copy=False)
    sale_order_count = fields.Integer(
        compute="_compute_sale_order_count",
    )
    notes = fields.Html(string="Terms and Notes")
    line_count = fields.Integer(compute="_compute_counts")
    ticket_count = fields.Integer(compute="_compute_counts")
    total_quantity = fields.Float(compute="_compute_totals", store=True)
    delivered_quantity = fields.Float(compute="_compute_totals", store=True)
    remaining_quantity = fields.Float(compute="_compute_totals", store=True)
    amount_untaxed = fields.Monetary(compute="_compute_totals", store=True)

    @api.depends("line_ids.quantity", "line_ids.delivered_quantity", "line_ids.price_subtotal")
    def _compute_totals(self):
        for contract in self:
            contract.total_quantity = sum(contract.line_ids.mapped("quantity"))
            contract.delivered_quantity = sum(
                contract.line_ids.mapped("delivered_quantity")
            )
            contract.remaining_quantity = max(
                contract.total_quantity - contract.delivered_quantity, 0.0
            )
            contract.amount_untaxed = sum(
                contract.line_ids.mapped("price_subtotal")
            )

    def _compute_counts(self):
        for contract in self:
            contract.line_count = len(contract.line_ids)
            contract.ticket_count = len(contract.ticket_ids)

    def _compute_sale_order_count(self):
        for contract in self:
            contract.sale_order_count = 1 if contract.sale_order_id else 0

    @api.constrains("date_start", "date_end")
    def _check_dates(self):
        for contract in self:
            if contract.date_start and contract.date_end:
                if contract.date_end < contract.date_start:
                    raise ValidationError(
                        _("The contract end date cannot be before the start date.")
                    )

    @api.constrains("line_ids")
    def _check_lines(self):
        for contract in self:
            if contract.state != "draft" and not contract.line_ids:
                raise ValidationError(_("A contract must contain at least one line."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "ready.mix.contract"
                ) or _("New")
        return super().create(vals_list)

    def action_confirm(self):
        for contract in self:
            if not contract.line_ids:
                raise UserError(_("Add at least one contract line before confirming."))
            contract.state = "confirmed"

    def action_start(self):
        for contract in self:
            if contract.state not in ("confirmed", "delivered"):
                raise UserError(_("Only a confirmed contract can be put in progress."))
            contract.state = "delivered"

    def action_close(self):
        for contract in self:
            contract.state = "closed"

    def action_cancel(self):
        for contract in self:
            if contract.ticket_ids.filtered(lambda ticket: ticket.state == "delivered"):
                raise UserError(
                    _("A contract with delivered tickets cannot be cancelled.")
                )
            contract.state = "cancelled"

    def action_reset_draft(self):
        for contract in self:
            contract.state = "draft"

    def action_create_sale_order(self):
        self.ensure_one()
        if self.sale_order_id:
            return self.action_view_sale_order()
        if not self.line_ids:
            raise UserError(_("Add at least one contract line before creating an order."))

        order = self.env["sale.order"].create(
            {
                "partner_id": self.partner_id.id,
                "partner_invoice_id": self.partner_id.id,
                "partner_shipping_id": (
                    self.delivery_address_id.id or self.partner_id.id
                ),
                "company_id": self.company_id.id,
                "user_id": self.user_id.id,
                "client_order_ref": self.name,
                "origin": self.name,
            }
        )
        for contract_line in self.line_ids:
            product = contract_line.product_id
            if not product:
                raise UserError(
                    _("Configure a product variant for %s.")
                    % contract_line.product_template_id.display_name
                )
            self.env["sale.order.line"].create(
                {
                    "order_id": order.id,
                    "product_id": product.id,
                    "name": contract_line.name,
                    "product_uom_qty": contract_line.quantity,
                    "product_uom": contract_line.uom_id.id,
                    "price_unit": contract_line.price_unit,
                    "discount": contract_line.discount,
                    "tax_ids": [(6, 0, contract_line.tax_ids.ids)],
                }
            )
        self.sale_order_id = order
        return self.action_view_sale_order()

    def action_view_sale_order(self):
        self.ensure_one()
        if not self.sale_order_id:
            raise UserError(_("No sales order is linked to this contract."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Sales Order"),
            "res_model": "sale.order",
            "res_id": self.sale_order_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_create_delivery_ticket(self):
        self.ensure_one()
        if self.state not in ("confirmed", "delivered"):
            raise UserError(_("Deliveries can only be created for active contracts."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Create Delivery Ticket"),
            "res_model": "ready.mix.delivery.ticket",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_contract_id": self.id,
                "default_date": fields.Datetime.now(),
            },
        }


class ReadyMixContractLine(models.Model):
    _name = "ready.mix.contract.line"
    _description = "Ready-Mix Contract Line"
    _order = "sequence, id"

    sequence = fields.Integer(default=10)
    contract_id = fields.Many2one(
        "ready.mix.contract", required=True, ondelete="cascade"
    )
    product_template_id = fields.Many2one(
        "product.template",
        string="Concrete Mix",
        required=True,
        domain="[('sale_ok', '=', True)]",
    )
    product_id = fields.Many2one(
        "product.product",
        string="Product Variant",
        domain="[('product_tmpl_id', '=', product_template_id), ('sale_ok', '=', True)]",
    )
    name = fields.Text(string="Description", required=True)
    uom_id = fields.Many2one(
        "uom.uom", string="Unit of Measure", required=True
    )
    quantity = fields.Float(string="Contract Quantity", digits="Product Unit of Measure")
    delivered_quantity = fields.Float(
        string="Delivered Quantity",
        compute="_compute_delivered_quantity",
        store=True,
    )
    remaining_quantity = fields.Float(
        string="Remaining Quantity",
        compute="_compute_delivered_quantity",
        store=True,
    )
    price_unit = fields.Monetary(string="Unit Price")
    currency_id = fields.Many2one(
        "res.currency", related="contract_id.currency_id", store=True
    )
    discount = fields.Float(string="Discount (%)")
    tax_ids = fields.Many2many("account.tax", string="Taxes")
    price_subtotal = fields.Monetary(
        string="Subtotal", compute="_compute_amount", store=True
    )

    @api.onchange("product_template_id")
    def _onchange_product_template_id(self):
        if self.product_template_id:
            product = (
                self.product_template_id.product_variant_id
                or self.product_template_id.product_variant_ids[:1]
            )
            self.product_id = product
            self.name = self.product_template_id.display_name
            self.uom_id = self.product_template_id.uom_id
            self.price_unit = self.product_template_id.list_price
            self.tax_ids = self.product_template_id.taxes_id

    @api.onchange("product_id")
    def _onchange_product_id(self):
        if self.product_id:
            self.product_template_id = self.product_id.product_tmpl_id
            self.name = self.product_id.display_name
            self.uom_id = self.product_id.uom_id
            self.price_unit = self.product_id.lst_price
            self.tax_ids = self.product_id.taxes_id

    @api.depends(
        "quantity",
        "contract_id.ticket_ids.quantity",
        "contract_id.ticket_ids.contract_line_id",
        "contract_id.ticket_ids.state",
    )
    def _compute_delivered_quantity(self):
        for line in self:
            line.delivered_quantity = sum(
                line.contract_id.ticket_ids.filtered(
                    lambda ticket: ticket.contract_line_id == line
                    and ticket.state == "delivered"
                ).mapped("quantity")
            )
            line.remaining_quantity = max(
                line.quantity - line.delivered_quantity, 0.0
            )

    @api.depends("quantity", "price_unit", "discount", "tax_ids")
    def _compute_amount(self):
        for line in self:
            price = line.price_unit * (1 - (line.discount or 0.0) / 100.0)
            line.price_subtotal = line.quantity * price

    @api.constrains("quantity")
    def _check_quantity(self):
        for line in self:
            if line.quantity <= 0:
                raise ValidationError(_("Contract quantity must be greater than zero."))


class ReadyMixDeliveryTicket(models.Model):
    _name = "ready.mix.delivery.ticket"
    _description = "Ready-Mix Delivery Ticket"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    name = fields.Char(
        string="Ticket Number",
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _("New"),
    )
    contract_id = fields.Many2one(
        "ready.mix.contract",
        required=True,
        ondelete="cascade",
        tracking=True,
    )
    contract_line_id = fields.Many2one(
        "ready.mix.contract.line",
        string="Concrete Mix",
        required=True,
        domain="[('contract_id', '=', contract_id)]",
    )
    product_id = fields.Many2one(
        "product.product",
        related="contract_line_id.product_id",
        store=True,
    )
    product_template_id = fields.Many2one(
        "product.template",
        related="contract_line_id.product_template_id",
        store=True,
    )
    quantity = fields.Float(
        string="Delivered Quantity",
        required=True,
        digits="Product Unit of Measure",
        tracking=True,
    )
    uom_id = fields.Many2one(
        "uom.uom",
        related="contract_line_id.uom_id",
        store=True,
    )
    date = fields.Datetime(
        string="Delivery Date",
        required=True,
        default=fields.Datetime.now,
        tracking=True,
    )
    truck_number = fields.Char(string="Truck / Mixer Number")
    driver_name = fields.Char(string="Driver")
    plant_location = fields.Char(string="Plant")
    site_address = fields.Char(
        string="Delivery Address",
        related="contract_id.delivery_address_id.contact_address",
    )
    state = fields.Selection(
        [("draft", "Draft"), ("delivered", "Delivered"), ("cancelled", "Cancelled")],
        default="draft",
        required=True,
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", related="contract_id.company_id", store=True
    )
    notes = fields.Text(string="Notes")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "ready.mix.delivery.ticket"
                ) or _("New")
        return super().create(vals_list)

    @api.onchange("contract_line_id")
    def _onchange_contract_line_id(self):
        if self.contract_line_id:
            self.quantity = min(
                self.contract_line_id.remaining_quantity or 0.0,
                self.quantity or 0.0,
            )

    @api.constrains("quantity")
    def _check_quantity(self):
        for ticket in self:
            if ticket.quantity <= 0:
                raise ValidationError(_("Delivered quantity must be greater than zero."))
            if ticket.state == "delivered":
                delivered = sum(
                    ticket.contract_line_id.contract_id.ticket_ids.filtered(
                        lambda item: item.contract_line_id == ticket.contract_line_id
                        and item.state == "delivered"
                        and item.id != ticket.id
                    ).mapped("quantity")
                )
                if delivered + ticket.quantity > ticket.contract_line_id.quantity:
                    raise ValidationError(
                        _("A delivery cannot exceed the contract line quantity.")
                    )

    def action_deliver(self):
        for ticket in self:
            if ticket.contract_id.state not in ("confirmed", "delivered"):
                raise UserError(_("The contract is not active."))
            ticket.state = "delivered"
            if ticket.contract_id.state == "confirmed":
                ticket.contract_id.state = "delivered"

    def action_cancel(self):
        for ticket in self:
            ticket.state = "cancelled"

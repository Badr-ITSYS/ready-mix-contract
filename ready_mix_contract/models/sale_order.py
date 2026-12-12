from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    ready_mix_contract_ids = fields.One2many(
        "ready.mix.contract",
        "sale_order_id",
        string="Ready-Mix Contracts",
        copy=False,
    )
    ready_mix_contract_count = fields.Integer(
        string="Ready-Mix Contract Count",
        compute="_compute_ready_mix_contract_count",
    )

    @api.depends("ready_mix_contract_ids")
    def _compute_ready_mix_contract_count(self):
        for order in self:
            order.ready_mix_contract_count = len(order.ready_mix_contract_ids)

    def action_view_ready_mix_contracts(self):
        self.ensure_one()
        action = self.env.ref(
            "ready_mix_contract.action_ready_mix_contract"
        ).sudo().read()[0]
        action["domain"] = [("sale_order_id", "=", self.id)]
        action["context"] = {
            "default_partner_id": self.partner_id.id,
            "default_sale_order_id": self.id,
        }
        if len(self.ready_mix_contract_ids) == 1:
            action.update(
                {
                    "res_id": self.ready_mix_contract_ids.id,
                    "view_mode": "form",
                    "views": [(False, "form")],
                }
            )
        return action

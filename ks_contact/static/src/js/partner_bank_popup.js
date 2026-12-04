/** @odoo-module **/

import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { X2ManyFieldDialog } from "@web/views/fields/relational_utils";

patch(X2ManyFieldDialog.prototype, {
    setup() {
        super.setup(...arguments);
        this.ksDialogService = useService("dialog");
        this._ksBankRecordSaved = false;
    },

    async save({ saveAndNew }) {
        const changes = this.record._changes || {};
        const bankDetailsChanged =
            this.record.isNew || "acc_number" in changes || "bank_id" in changes;
        if (this.record.resModel === "res.partner.bank" && bankDetailsChanged) {
            const isValid = await this.record.checkValidity({ displayNotification: true });
            if (!isValid) {
                return false;
            }
            const okClicked = await new Promise((resolve) => {
                let confirmed = false;
                this.ksDialogService.add(
                    AlertDialog,
                    {
                        title: _t("Required Document"),
                        body: _t("Attach required Document e.g. cheque"),
                        confirmLabel: _t("OK"),
                        confirm: () => {
                            confirmed = true;
                        },
                    },
                    {
                        onClose: () => resolve(confirmed),
                    }
                );
            });
            if (!okClicked) {
                return false;
            }
        }

        const saved = await super.save({ saveAndNew });
        if (saved && this.record.resModel === "res.partner.bank") {
            this._ksBankRecordSaved = true;
            if (!saveAndNew) {
                const root = this.record.model.root;
                if (root && root.resModel === "res.partner" && root.dirty) {
                    await root.save();
                }
            }
        }
        return saved;
    },

    async discard() {
        await super.discard(...arguments);
        if (this._ksBankRecordSaved) {
            const root = this.record.model.root;
            if (root && root.resModel === "res.partner" && root.dirty) {
                await root.save();
            }
        }
    },
});

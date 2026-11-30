"""Pure receiving rules. No provider calls, clock access or database writes."""
from datetime import date

from .schemas import ExtractedPalletData, ReceivingSOPRule, RuleVerificationResult, Verdict

MIN_CAMERA_CONFIDENCE = .95


def verify(
    observation: ExtractedPalletData, rule: ReceivingSOPRule, *,
    expected_sku: str, expected_lot: str | None, received_on: date,
) -> RuleVerificationResult:
    def result(verdict, reason=None, destination=None):
        return RuleVerificationResult(verdict=verdict, reasons=[reason] if reason else [],
                                      cited_sop_clause=rule.sop_clause_id, destination=destination)

    if (observation.lot_number is None or observation.expiry_date is None
            or (observation.source not in ("VOICE_FALLBACK", "MANUAL_ENTRY")
                and (observation.ocr_confidence is None or observation.ocr_confidence < MIN_CAMERA_CONFIDENCE))):
        return result(Verdict.RETRY_WIPE_OR_VOICE, "Label unclear. Wipe the label or verify its lot and expiry directly.")

    readings = (observation.ble_temp_c, observation.manual_temp_c)
    if observation.ble_excursion or any(value is not None and not rule.min_c <= value <= rule.max_c for value in readings) \
            or observation.temp_strip_state == "RED_BREACHED":
        return result(Verdict.QUARANTINE, "Temperature excursion detected", rule.quarantine_zone)

    remaining = (observation.expiry_date - received_on).days
    if remaining < rule.shelf_days:
        return result(Verdict.QUARANTINE, "Remaining shelf life is below the published minimum", rule.quarantine_zone)

    if observation.sku is None:
        return result(Verdict.RETRY_WIPE_OR_VOICE, "Verify the product SKU before continuing.")
    if observation.sku.upper() != expected_sku.upper() or observation.sku.upper() != rule.sku.upper():
        return result(Verdict.QUARANTINE, "SKU differs from the expected purchase-order pallet", rule.quarantine_zone)
    if expected_lot and observation.lot_number.upper() != expected_lot.upper():
        return result(Verdict.QUARANTINE, "Lot differs from the expected purchase-order pallet", rule.quarantine_zone)

    if observation.temp_strip_state != rule.strip_pass_state:
        return result(Verdict.RETRY_WIPE_OR_VOICE, "Verify the temperature indicator before continuing.")
    return result(Verdict.PASS, destination=rule.assigned_bay)


def legacy_hold_reasons(body, pallet, rule, received_on):
    """Retain the live pilot behaviour for orders pinned to older rule versions."""
    reasons = []
    if body.lot is None:
        reasons.append("Lot number could not be verified")
    elif pallet["expected_lot"] and body.lot.upper() != pallet["expected_lot"].upper():
        reasons.append("Lot number differs from the purchase order")
    if body.expires_on is None:
        reasons.append("Expiry date could not be verified")
    elif (body.expires_on - received_on).days < rule["shelf_days"]:
        reasons.append("Remaining shelf life is below the published minimum")
    if body.temperature_c is None:
        reasons.append("Temperature could not be verified")
    elif not rule["min_c"] <= body.temperature_c <= rule["max_c"]:
        reasons.append("Temperature is outside the published range")
    if body.indicator == "tripped":
        reasons.append("Temperature indicator shows an excursion")
    elif body.indicator == "unreadable":
        reasons.append("Temperature indicator could not be verified")
    return reasons

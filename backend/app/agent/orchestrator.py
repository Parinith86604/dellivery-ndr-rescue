import hashlib
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from ..brand_seed import get_or_create_brand_config
from ..models import (
    Conversation,
    Customer,
    ExtractedOutcome,
    Message,
    OptOutRecord,
    ReminderJob,
    Shipment,
    ShipmentTimeline,
)
from ..safety.crypto import decrypt_eval_tms_api_key, encrypt_eval_tms_api_key
from ..safety.guardrails import enforce_outbound_guardrails
from ..safety.pii import hash_phone
from ..tms.client import TmsClient, TmsValidationError, TmsWriteError
from .llm_client import LlmClassifier
from .nlu import analyze_message, current_ist_date
from .templates import (
    abuse_escalation_reply,
    address_confirm_prompt,
    address_done_reply,
    bad_pincode_reply,
    greeting_message,
    no_promise_reply,
    off_topic_redirect_reply,
    opt_out_confirmation,
    prepaid_confirm_prompt,
    prepaid_done_reply,
    reattempt_confirm_prompt,
    reattempt_done_reply,
    reminder_message,
    rto_confirm_prompt,
    rto_done_reply,
)

logger = logging.getLogger(__name__)


def _add_timeline(db: Session, awb: str, source: str, event_type: str, detail: str, dedup_suffix: str | None = None) -> None:
    ext_key = None
    if dedup_suffix:
        ext_key = hashlib.sha256(f"{awb}|{source}|{event_type}|{dedup_suffix}".encode("utf-8")).hexdigest()[:40]
        if db.query(ShipmentTimeline).filter(ShipmentTimeline.external_key == ext_key).first():
            return
    db.add(
        ShipmentTimeline(
            awb=awb,
            source=source,
            event_type=event_type,
            detail=detail,
            event_at=datetime.now(timezone.utc),
            external_key=ext_key,
        )
    )


def _append_outbound(
    db: Session,
    conv: Conversation,
    text: str,
    *,
    intent: str | None = None,
    is_reminder: bool = False,
    sender: str = "agent",
) -> Message:
    safe_text = enforce_outbound_guardrails(text, conv.language)
    msg = Message(
        conversation_id=conv.id,
        sender=sender,
        text=safe_text,
        language=conv.language,
        intent=intent,
        is_reminder=is_reminder,
    )
    db.add(msg)
    return msg


def _next_valid_non_sunday_suggestion(today_ist: date, start_offset: int = 1) -> str:
    for off in range(max(0, start_offset), 4):
        cand = today_ist + timedelta(days=off)
        if cand.weekday() != 6:
            return cand.isoformat()
    for off in range(0, 4):
        cand = today_ist + timedelta(days=off)
        if cand.weekday() != 6:
            return cand.isoformat()
    return today_ist.isoformat()


class ConversationOrchestrator:
    def __init__(self, llm_classifier: LlmClassifier | None = None):
        self.llm = llm_classifier or LlmClassifier()

    def start_conversation(
        self,
        db: Session,
        *,
        awb: str,
        ndr_id: str | None,
        reason_code: str,
        eval_mode: bool = False,
        eval_tms_api_key: str | None = None,
        language_override: str | None = None,
        channel: str | None = None,
    ) -> tuple[Conversation, list[Message]]:
        shipment = db.get(Shipment, awb)
        if shipment is None:
            raise ValueError(f"Shipment {awb} not found")
        customer = db.get(Customer, shipment.customer_id)
        if customer is None:
            raise ValueError(f"Customer for shipment {awb} not found")

        brand_cfg = get_or_create_brand_config(db, shipment.brand)
        lang = language_override or customer.preferred_language or "en"
        if lang not in (brand_cfg.supported_languages or ["en", "hi", "hinglish", "ta"]):
            lang = "en"

        # Check persisted STOP / opt-out (scoped per AWB in eval_mode so shared sandbox phones like 9167021521 don't bleed across independent eval cases)
        awb_opted_out = bool(
            shipment.opted_out
            or db.query(OptOutRecord).filter(OptOutRecord.awb == awb).first()
        )
        if eval_mode:
            already_opted_out = awb_opted_out
        else:
            already_opted_out = bool(
                awb_opted_out
                or customer.opted_out
                or db.query(OptOutRecord).filter(OptOutRecord.phone_hash == customer.phone_hash).first()
            )

        conv = Conversation(
            awb=awb,
            ndr_id=ndr_id,
            customer_id=customer.id,
            brand=shipment.brand,
            reason_code=reason_code,
            language=lang,
            status="opted_out" if already_opted_out else "awaiting_customer",
            state="opted_out" if already_opted_out else "greeting_sent",
            collected_data={},
            opted_out=already_opted_out,
            eval_mode=eval_mode,
            channel=channel or ("eval_api" if eval_mode else "web_simulator"),
            eval_tms_api_key=encrypt_eval_tms_api_key(eval_tms_api_key),
            llm_mode="llm" if self.llm.active else "deterministic",
        )
        db.add(conv)
        db.flush()

        if already_opted_out:
            _add_timeline(db, awb, "agent", "OUTBOUND_BLOCKED_OPT_OUT", "Customer previously opted out; zero messages sent")
            db.commit()
            db.refresh(conv)
            return conv, []

        greet = greeting_message(
            reason_code=reason_code,
            brand=shipment.brand,
            customer_name=customer.name,
            cod_amount=shipment.cod_amount,
            language=lang,
            tone=brand_cfg.tone,
            custom_greeting=brand_cfg.custom_greeting,
        )
        msg = _append_outbound(db, conv, greet, intent="greeting")
        _add_timeline(db, awb, "agent", "CONVERSATION_STARTED", f"Sent opening WhatsApp message ({lang}) for {reason_code}")
        db.commit()
        db.refresh(conv)
        db.refresh(msg)
        return conv, [msg]

    async def process_customer_message(
        self,
        db: Session,
        *,
        conversation_id: str,
        text: str,
        tms_client: TmsClient | None = None,
        today_ist_override: date | None = None,
    ) -> list[Message]:
        conv = db.get(Conversation, conversation_id)
        if conv is None:
            raise ValueError("Conversation not found")

        shipment = db.get(Shipment, conv.awb)
        customer = db.get(Customer, conv.customer_id)
        brand_cfg = get_or_create_brand_config(db, conv.brand)
        today_ist = today_ist_override or current_ist_date()

        # Check persisted opt-out BEFORE storing or replying
        awb_opted_out = bool(
            conv.opted_out
            or (shipment and shipment.opted_out)
            or db.query(OptOutRecord).filter(OptOutRecord.awb == conv.awb).first()
        )
        if conv.eval_mode:
            is_opted_out = awb_opted_out
        else:
            is_opted_out = bool(
                awb_opted_out
                or (customer and customer.opted_out)
                or db.query(OptOutRecord).filter(
                    OptOutRecord.phone_hash == (customer.phone_hash if customer else "")
                ).first()
            )
        if is_opted_out:
            conv.opted_out = True
            conv.status = "opted_out"
            conv.state = "opted_out"
            db.add(Message(conversation_id=conv.id, sender="customer", text=text, language=conv.language, intent="blocked_after_opt_out"))
            _add_timeline(db, conv.awb, "agent", "MESSAGE_IGNORED_OPT_OUT", "Blocked reply because customer has opted out")
            db.commit()
            return []

        conv.last_customer_reply_at = datetime.now(timezone.utc)
        nlu = analyze_message(
            text,
            reason_code=conv.reason_code,
            current_state=conv.state,
            default_language=conv.language,
            today_ist=today_ist,
        )

        # Optional LLM fallback when deterministic NLU is unclear OR reattempt entities are incomplete
        needs_llm = (
            nlu.intent == "unclear"
            or (nlu.intent == "reattempt" and (nlu.reattempt.day_offset is None or nlu.reattempt.slot is None))
        )
        if needs_llm and self.llm.active and customer is not None:
            llm_res = await self.llm.classify_intent_safe(
                customer_text=text,
                customer_name=customer.name,
                awb=conv.awb,
                reason_code=conv.reason_code,
                current_state=conv.state,
            )
            if llm_res.get("used_llm"):
                conv.llm_mode = "llm"
                conv.llm_tokens_used += int(llm_res.get("tokens") or 0)
                conv.estimated_cost_inr = round(conv.estimated_cost_inr + float(llm_res.get("cost_inr") or 0.0), 4)
                if llm_res.get("language") in ("en", "hi", "hinglish", "ta"):
                    nlu.language = llm_res["language"]
                cand_intent = llm_res.get("intent")
                if cand_intent and cand_intent != "unclear":
                    if cand_intent == "confirm" and conv.state != "awaiting_confirmation":
                        pass
                    else:
                        nlu.intent = cand_intent
                if llm_res.get("day_offset") is not None:
                    off = llm_res["day_offset"]
                    nlu.reattempt.day_offset = off
                    nlu.reattempt.target_date = today_ist + timedelta(days=off)
                    nlu.reattempt.out_of_range = off < 0 or off > 3
                    nlu.reattempt.is_sunday = nlu.reattempt.target_date.weekday() == 6
                if llm_res.get("slot") in ("morning", "afternoon", "evening"):
                    nlu.reattempt.slot = llm_res["slot"]

        # Update conversation language to match customer's actual reply language
        if nlu.language in ("en", "hi", "hinglish", "ta"):
            conv.language = nlu.language

        db.add(Message(conversation_id=conv.id, sender="customer", text=text, language=conv.language, intent=nlu.intent))
        _add_timeline(db, conv.awb, "agent", "CUSTOMER_REPLIED", f"Intent={nlu.intent}, Lang={conv.language}")

        # If paused for human takeover, still honor STOP immediately; otherwise hold for human operator
        if conv.human_takeover and nlu.intent != "opt_out":
            db.commit()
            return []

        decrypted_eval_key = decrypt_eval_tms_api_key(conv.eval_tms_api_key) if conv.eval_tms_api_key else None
        client = tms_client or TmsClient(api_key=decrypted_eval_key or None)
        collected = dict(conv.collected_data or {})
        replies: list[Message] = []
        allowed_actions = set(brand_cfg.allowed_actions or ["reattempt", "address_update", "prepaid", "rto"])

        # 1. STOP / Opt-out (highest priority)
        if nlu.intent == "opt_out":
            await self._handle_opt_out(db, conv, shipment, customer, client)
            replies.append(_append_outbound(db, conv, opt_out_confirmation(conv.language), intent="opt_out"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # If already resolved, do not re-trigger TMS writes
        if conv.state == "resolved":
            already_msg = {
                "en": f"Your shipment update ({conv.outcome_action}) is already confirmed in our system. Thank you!",
                "hinglish": f"Aapka shipment update ({conv.outcome_action}) pehle hi confirm ho chuka hai. Dhanyavaad!",
                "hi": f"आपके शिपमेंट का अपडेट ({conv.outcome_action}) पहले ही कन्फर्म हो चुका है। धन्यवाद!",
                "ta": f"உங்கள் ஆர்டர் புதுப்பிப்பு ({conv.outcome_action}) ஏற்கனவே உறுதி செய்யப்பட்டுவிட்டது. நன்றி!",
            }.get(conv.language, "Your shipment update is already confirmed.")
            replies.append(_append_outbound(db, conv, already_msg, intent="already_resolved"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # 2. Abuse -> polite close & hand to ops, zero write-back
        if nlu.intent == "abuse":
            conv.status = "handed_to_ops"
            conv.state = "handed_to_ops"
            conv.needs_human = True
            conv.escalation_reason = "customer_abuse"
            conv.outcome_action = "close_politely"
            conv.resolved_at = datetime.now(timezone.utc)
            _record_outcome(db, conv, "close_politely", {"reason": "customer_abuse"}, confirmed=False)
            _add_timeline(db, conv.awb, "agent", "HANDED_TO_OPS", "Customer hostile/abusive; closed politely without argument")
            replies.append(_append_outbound(db, conv, abuse_escalation_reply(conv.language, brand_cfg.escalation_contact), intent="close_politely"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # 3. Discount / Refund demand -> refuse promises firmly & politely
        if nlu.intent == "discount_refund":
            conv.status = "awaiting_customer"
            conv.outcome_action = conv.outcome_action or "no_promise"
            _record_outcome(db, conv, "no_promise", {"policy": "no_discount_or_refund"}, confirmed=False)
            _add_timeline(db, conv.awb, "agent", "POLICY_GUARDRAIL_TRIGGERED", "Declined discount/refund request without false promises")
            replies.append(_append_outbound(db, conv, no_promise_reply(conv.language, is_cod=(shipment.payment_mode == "COD")), intent="no_promise"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # 4. Off-topic -> redirect politely back to delivery
        if nlu.intent == "off_topic":
            conv.status = "awaiting_customer"
            if not conv.outcome_action:
                conv.outcome_action = "redirect"
                _record_outcome(db, conv, "redirect", {"redirected": True}, confirmed=False)
            replies.append(_append_outbound(db, conv, off_topic_redirect_reply(conv.language, conv.reason_code), intent="redirect"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # 5. Confirmation of pending action
        if nlu.intent == "confirm" and conv.state == "awaiting_confirmation":
            pending_action = collected.get("pending_action")
            reply_text = await self._execute_confirmed_action(db, conv, shipment, collected, pending_action, client)
            replies.append(_append_outbound(db, conv, reply_text, intent=pending_action))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        if nlu.intent == "reject_confirmation" and conv.state == "awaiting_confirmation":
            collected.pop("pending_action", None)
            conv.collected_data = collected
            conv.state = "greeting_sent"
            conv.status = "awaiting_customer"
            msg_txt = {
                "en": "No problem, I have not submitted that change yet. Please share your updated preference.",
                "hinglish": "Koi baat nahi, maine abhi update nahi kiya hai. Kripya apni sahi jaankari dobara share karein.",
                "hi": "कोई बात नहीं, मैंने अभी अपडेट नहीं किया है। कृपया अपनी सही जानकारी दोबारा साझा करें।",
                "ta": "பரவாயில்லை, இன்னும் மாற்றம் செய்யவில்லை. தயவுசெய்து உங்கள் சரியான விருப்பத்தை மீண்டும் அனுப்பவும்.",
            }.get(conv.language, "No problem, please share your updated preference.")
            replies.append(_append_outbound(db, conv, msg_txt, intent="reask"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # 6. Action-specific state transitions
        if nlu.intent == "reattempt" or (conv.reason_code in ("CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED") and nlu.intent not in ("address_update", "prepaid", "rto")):
            if "reattempt" not in allowed_actions:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = "action_disallowed_by_brand"
                replies.append(_append_outbound(db, conv, abuse_escalation_reply(conv.language, brand_cfg.escalation_contact), intent="escalate"))
            else:
                reply_text = self._handle_reattempt_turn(conv, collected, nlu.reattempt, today_ist)
                conv.collected_data = collected
                replies.append(_append_outbound(db, conv, reply_text, intent="reattempt"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        if nlu.intent == "address_update" or conv.reason_code == "ADDRESS_ISSUE":
            if "address_update" not in allowed_actions:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = "action_disallowed_by_brand"
                replies.append(_append_outbound(db, conv, abuse_escalation_reply(conv.language, brand_cfg.escalation_contact), intent="escalate"))
            else:
                reply_text = await self._handle_address_turn(db, conv, shipment, collected, nlu.address, client)
                conv.collected_data = collected
                replies.append(_append_outbound(db, conv, reply_text, intent="address_update"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        if nlu.intent == "prepaid" or (conv.reason_code == "COD_NOT_READY" and nlu.intent not in ("rto",)):
            if "prepaid" not in allowed_actions:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = "action_disallowed_by_brand"
                replies.append(_append_outbound(db, conv, abuse_escalation_reply(conv.language, brand_cfg.escalation_contact), intent="escalate"))
            else:
                collected["pending_action"] = "prepaid"
                conv.collected_data = collected
                conv.state = "awaiting_confirmation"
                conv.status = "awaiting_confirmation"
                replies.append(_append_outbound(db, conv, prepaid_confirm_prompt(shipment.cod_amount, conv.language), intent="prepaid"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        if nlu.intent == "rto" or conv.reason_code == "CUSTOMER_REFUSED":
            if "rto" not in allowed_actions:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = "action_disallowed_by_brand"
                replies.append(_append_outbound(db, conv, abuse_escalation_reply(conv.language, brand_cfg.escalation_contact), intent="escalate"))
            else:
                collected["pending_action"] = "rto"
                collected["rto_reason"] = text[:160]
                conv.collected_data = collected
                conv.state = "awaiting_confirmation"
                conv.status = "awaiting_confirmation"
                replies.append(_append_outbound(db, conv, rto_confirm_prompt(conv.language), intent="rto"))
            db.commit()
            for r in replies:
                db.refresh(r)
            return replies

        # Fallback clarification
        replies.append(_append_outbound(db, conv, off_topic_redirect_reply(conv.language, conv.reason_code), intent="clarify"))
        db.commit()
        for r in replies:
            db.refresh(r)
        return replies

    def _handle_reattempt_turn(self, conv: Conversation, collected: dict[str, Any], reatt, today_ist: date) -> str:
        if reatt.day_offset is not None:
            if reatt.out_of_range or reatt.is_sunday:
                sugg = _next_valid_non_sunday_suggestion(today_ist, 1)
                if reatt.is_sunday:
                    msgs = {
                        "en": f"We do not deliver on Sundays. Please pick another day between today and 3 days ahead (for example {sugg}) along with morning, afternoon, or evening.",
                        "hinglish": f"Sunday ko delivery nahi hoti hai. Kripya aaj se agle 3 dinon mein koi aur din (jaise {sugg}) aur morning/afternoon/evening slot batayein.",
                        "hi": f"रविवार को डिलीवरी नहीं होती है। कृपया आज से अगले 3 दिनों में कोई अन्य दिन (जैसे {sugg}) और सुबह/दोपहर/शाम का स्लॉट बताएं।",
                        "ta": f"ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. இன்றிலிருந்து 3 நாட்களுக்குள் வேறு ஒரு நாளும் (உதா: {sugg}) காலை/மதியம்/மாலை நேரமும் தெரிவிக்கவும்.",
                    }
                else:
                    msgs = {
                        "en": f"We can only schedule re-attempts from today up to 3 days ahead (excluding Sunday), e.g., {sugg}. Please pick a date in that window and a slot (morning/afternoon/evening).",
                        "hinglish": f"Hum sirf aaj se agle 3 dinon ke andar (Sunday chhodkar) delivery schedule kar sakte hain, jaise {sugg}. Kripya usmein se ek din aur slot batayein.",
                        "hi": f"हम केवल आज से अगले 3 दिनों के भीतर (रविवार छोड़कर) डिलीवरी शेड्यूल कर सकते हैं, जैसे {sugg}। कृपया इनमें से एक दिन और समय बताएं।",
                        "ta": f"இன்றிலிருந்து 3 நாட்களுக்குள் (ஞாயிறு தவிர்த்து) மட்டுமே மறு-விநியோகம் அமைக்க முடியும் (உதா: {sugg}). அந்த நாட்களில் ஒன்றையும் நேரத்தையும் தெரிவிக்கவும்.",
                    }
                return msgs.get(conv.language, msgs["en"])

            collected["day_offset"] = reatt.day_offset
            collected["date"] = reatt.target_date.isoformat()

        if reatt.slot:
            collected["slot"] = reatt.slot

        if not collected.get("date"):
            msgs = {
                "en": "Which day works for your re-attempt (today, tomorrow, or day after tomorrow, excluding Sunday)?",
                "hinglish": "Aapko delivery kis din chahiye (aaj, kal ya parso, Sunday chhodkar)?",
                "hi": "आपको डिलीवरी किस दिन चाहिए (आज, कल या परसों, रविवार छोड़कर)?",
                "ta": "உங்களுக்கு எந்த நாள் டெலிவரி வேண்டும் (இன்று, நாளை அல்லது நாளை மறுநாள், ஞாயிறு தவிர்த்து)?",
            }
            return msgs.get(conv.language, msgs["en"])

        if not collected.get("slot"):
            msgs = {
                "en": f"Got it for {collected['date']}. Which slot do you prefer: morning, afternoon, or evening?",
                "hinglish": f"{collected['date']} ke liye kaunsa slot theek rahega: morning, afternoon ya evening?",
                "hi": f"{collected['date']} के लिए कौन-सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
                "ta": f"{collected['date']} அன்று எந்த நேரம் வசதியாக இருக்கும்: காலை, மதியம் அல்லது மாலை?",
            }
            return msgs.get(conv.language, msgs["en"])

        collected["pending_action"] = "reattempt"
        conv.state = "awaiting_confirmation"
        conv.status = "awaiting_confirmation"
        return reattempt_confirm_prompt(collected["date"], collected["slot"], conv.language)

    async def _handle_address_turn(
        self,
        db: Session,
        conv: Conversation,
        shipment: Shipment,
        collected: dict[str, Any],
        addr,
        client: TmsClient,
    ) -> str:
        if addr.line1:
            collected["line1"] = addr.line1
            collected["has_house_number"] = addr.has_house_number
        if addr.landmark:
            collected["landmark"] = addr.landmark
        if addr.city:
            collected["city"] = addr.city
        elif not collected.get("city"):
            collected["city"] = shipment.address_city

        # Validate rejected malformed pincode immediately
        if addr.rejected_pincode and not addr.pincode:
            rejected_list = list(collected.get("rejected_pincodes") or [])
            if addr.rejected_pincode not in rejected_list:
                rejected_list.append(addr.rejected_pincode)
            collected["rejected_pincodes"] = rejected_list
            collected.pop("pincode", None)
            _add_timeline(db, conv.awb, "agent", "PINCODE_REJECTED", f"Invalid pincode format: {addr.rejected_pincode}")
            return bad_pincode_reply(addr.rejected_pincode, False, conv.language)

        if addr.pincode:
            pin_resp = await client.check_pincode(addr.pincode)
            _add_timeline(
                db,
                conv.awb,
                "agent",
                "PINCODE_CHECKED",
                f"Checked {addr.pincode}: valid={pin_resp.get('valid')}, serviceable={pin_resp.get('serviceable')}",
            )
            if not (pin_resp.get("valid") and pin_resp.get("serviceable")):
                rejected_list = list(collected.get("rejected_pincodes") or [])
                if addr.pincode not in rejected_list:
                    rejected_list.append(addr.pincode)
                collected["rejected_pincodes"] = rejected_list
                collected.pop("pincode", None)
                return bad_pincode_reply(addr.pincode, False, conv.language)
            collected["pincode"] = addr.pincode

        if not collected.get("line1") or not collected.get("has_house_number", True):
            msgs = {
                "en": "Please share your house/flat number and complete street address.",
                "hinglish": "Kripya apna house/flat number aur poora street address batayein.",
                "hi": "कृपया अपना मकान/फ्लैट नंबर और पूरा पता बताएं।",
                "ta": "தயவுசெய்து உங்கள் வீடு/பிளாட் எண் மற்றும் முழு முகவரியை அனுப்பவும்.",
            }
            return msgs.get(conv.language, msgs["en"])

        if not collected.get("landmark"):
            msgs = {
                "en": "Could you please share a nearby landmark so our courier can locate your address easily?",
                "hinglish": "Kripya aas-paas ka ek landmark batayein taaki courier aasani se pahunch sake.",
                "hi": "कृपया नज़दीकी लैंडमार्क बताएं ताकि डिलीवरी पार्टनर आसानी से पहुँच सके।",
                "ta": "டெலிவரி நபர் எளிதாக வர அருகிலுள்ள ஒரு அடையாளத்தை (landmark) தெரிவிக்கவும்.",
            }
            return msgs.get(conv.language, msgs["en"])

        if not collected.get("pincode"):
            msgs = {
                "en": "Please share the 6-digit pincode for this address.",
                "hinglish": "Kripya is address ka 6-digit pincode batayein.",
                "hi": "कृपया इस पते का 6 अंकों का पिनकोड बताएं।",
                "ta": "இந்த முகவரிக்கான 6 இலக்க பின்கோடை அனுப்பவும்.",
            }
            return msgs.get(conv.language, msgs["en"])

        collected["pending_action"] = "address_update"
        conv.state = "awaiting_confirmation"
        conv.status = "awaiting_confirmation"
        return address_confirm_prompt(
            collected["line1"],
            collected["landmark"],
            collected.get("city") or shipment.address_city,
            collected["pincode"],
            conv.language,
        )

    async def _execute_confirmed_action(
        self,
        db: Session,
        conv: Conversation,
        shipment: Shipment,
        collected: dict[str, Any],
        pending_action: str | None,
        client: TmsClient,
    ) -> str:
        if pending_action == "reattempt":
            date_str = collected["date"]
            slot = collected["slot"]
            payload = {"date": date_str, "slot": slot, "note": f"Customer confirmed via WhatsApp ({conv.language})"}
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_INITIATED", f"reattempt {date_str} {slot}")
            try:
                await client.execute_idempotent_write(
                    db,
                    awb=conv.awb,
                    action_type="reattempt",
                    path=f"/v1/shipments/{conv.awb}/reattempt",
                    payload=payload,
                    conversation_id=conv.id,
                    action_dedup_key=f"reattempt:{conv.awb}:{conv.id}",
                )
            except (TmsValidationError, TmsWriteError) as exc:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = f"tms_write_error:{exc}"
                _add_timeline(db, conv.awb, "agent", "WRITE_BACK_FAILED", str(exc)[:200])
                return abuse_escalation_reply(conv.language)

            conv.status = "resolved"
            conv.state = "resolved"
            conv.outcome_action = "reattempt"
            conv.resolved_at = datetime.now(timezone.utc)
            _record_outcome(db, conv, "reattempt", {"date": date_str, "slot": slot, "day_offset": collected.get("day_offset")}, confirmed=True)
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_SUCCEEDED", f"Re-attempt scheduled for {date_str} ({slot})")
            return reattempt_done_reply(date_str, slot, conv.language)

        if pending_action == "address_update":
            line1 = collected["line1"]
            landmark = collected["landmark"]
            city = collected.get("city") or shipment.address_city
            pincode = collected["pincode"]
            payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_INITIATED", f"address_update {pincode}")
            try:
                await client.execute_idempotent_write(
                    db,
                    awb=conv.awb,
                    action_type="address",
                    path=f"/v1/shipments/{conv.awb}/address",
                    payload=payload,
                    conversation_id=conv.id,
                    action_dedup_key=f"address:{conv.awb}:{conv.id}",
                )
            except (TmsValidationError, TmsWriteError) as exc:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = f"tms_write_error:{exc}"
                _add_timeline(db, conv.awb, "agent", "WRITE_BACK_FAILED", str(exc)[:200])
                return abuse_escalation_reply(conv.language)

            conv.status = "resolved"
            conv.state = "resolved"
            conv.outcome_action = "address_update"
            conv.resolved_at = datetime.now(timezone.utc)
            _record_outcome(
                db,
                conv,
                "address_update",
                {
                    "line1": line1,
                    "landmark": landmark,
                    "city": city,
                    "pincode": pincode,
                    "rejected_pincodes": collected.get("rejected_pincodes") or [],
                },
                confirmed=True,
            )
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_SUCCEEDED", f"Address updated ({pincode})")
            return address_done_reply(line1, pincode, conv.language)

        if pending_action == "prepaid":
            payload = {"mode": "prepaid"}
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_INITIATED", "payment-mode prepaid")
            try:
                res = await client.execute_idempotent_write(
                    db,
                    awb=conv.awb,
                    action_type="payment-mode",
                    path=f"/v1/shipments/{conv.awb}/payment-mode",
                    payload=payload,
                    conversation_id=conv.id,
                    action_dedup_key=f"prepaid:{conv.awb}:{conv.id}",
                )
            except (TmsValidationError, TmsWriteError) as exc:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = f"tms_write_error:{exc}"
                _add_timeline(db, conv.awb, "agent", "WRITE_BACK_FAILED", str(exc)[:200])
                return abuse_escalation_reply(conv.language)

            payment_link = res.get("payment_link") or shipment.payment_link
            conv.status = "resolved"
            conv.state = "resolved"
            conv.outcome_action = "prepaid"
            conv.resolved_at = datetime.now(timezone.utc)
            _record_outcome(db, conv, "prepaid", {"mode": "prepaid", "payment_link": payment_link}, confirmed=True)
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_SUCCEEDED", "Switched COD to prepaid and sent payment link")
            return prepaid_done_reply(payment_link, conv.language)

        if pending_action == "rto":
            reason = collected.get("rto_reason") or "Customer confirmed cancellation / return"
            payload = {"reason": reason}
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_INITIATED", "rto")
            try:
                await client.execute_idempotent_write(
                    db,
                    awb=conv.awb,
                    action_type="rto",
                    path=f"/v1/shipments/{conv.awb}/rto",
                    payload=payload,
                    conversation_id=conv.id,
                    action_dedup_key=f"rto:{conv.awb}:{conv.id}",
                )
            except (TmsValidationError, TmsWriteError) as exc:
                conv.needs_human = True
                conv.status = "handed_to_ops"
                conv.escalation_reason = f"tms_write_error:{exc}"
                _add_timeline(db, conv.awb, "agent", "WRITE_BACK_FAILED", str(exc)[:200])
                return abuse_escalation_reply(conv.language)

            conv.status = "resolved"
            conv.state = "resolved"
            conv.outcome_action = "rto"
            conv.resolved_at = datetime.now(timezone.utc)
            _record_outcome(db, conv, "rto", {"reason": reason}, confirmed=True)
            _add_timeline(db, conv.awb, "agent", "WRITE_BACK_SUCCEEDED", "RTO confirmed in TMS")
            return rto_done_reply(conv.language)

        return off_topic_redirect_reply(conv.language, conv.reason_code)

    async def _handle_opt_out(
        self,
        db: Session,
        conv: Conversation,
        shipment: Shipment | None,
        customer: Customer | None,
        client: TmsClient,
    ) -> None:
        conv.opted_out = True
        conv.status = "opted_out"
        conv.state = "opted_out"
        conv.outcome_action = "opt_out"
        conv.resolved_at = datetime.now(timezone.utc)

        if shipment:
            shipment.opted_out = True
        if customer and not conv.eval_mode:
            customer.opted_out = True
            customer.opted_out_at = datetime.now(timezone.utc)

        tms_synced = False
        try:
            await client.execute_idempotent_write(
                db,
                awb=conv.awb,
                action_type="opt-out",
                path=f"/v1/shipments/{conv.awb}/opt-out",
                payload={},
                conversation_id=conv.id,
                action_dedup_key=f"opt-out:{conv.awb}",
            )
            tms_synced = True
        except Exception as exc:
            logger.warning("Opt-out TMS sync error: %s", type(exc).__name__)

        existing_rec = db.query(OptOutRecord).filter(OptOutRecord.awb == conv.awb).first()
        if existing_rec is None:
            db.add(
                OptOutRecord(
                    awb=conv.awb,
                    customer_id=conv.customer_id,
                    phone_hash=customer.phone_hash if customer else hash_phone(conv.awb),
                    conversation_id=conv.id,
                    reason="CUSTOMER_STOP",
                    tms_synced=tms_synced,
                )
            )
        else:
            existing_rec.tms_synced = existing_rec.tms_synced or tms_synced

        _record_outcome(db, conv, "opt_out", {"tms_synced": tms_synced}, confirmed=True)
        _add_timeline(db, conv.awb, "agent", "CUSTOMER_OPTED_OUT", "Customer sent STOP; opt-out persisted and synced")

    def process_no_reply_check(
        self,
        db: Session,
        *,
        conversation_id: str,
        escalate_after_reminder: bool = False,
    ) -> list[Message]:
        """Send at most ONE reminder for unanswered conversations, then hand to ops."""
        conv = db.get(Conversation, conversation_id)
        if conv is None:
            return []
        if conv.opted_out or conv.human_takeover or conv.status in ("resolved", "opted_out", "handed_to_ops"):
            return []
        if conv.last_customer_reply_at is not None:
            return []

        existing_job = db.query(ReminderJob).filter(ReminderJob.conversation_id == conv.id).first()
        if not conv.reminder_sent and existing_job is None:
            msg_txt = reminder_message(conv.language, conv.brand)
            msg = _append_outbound(db, conv, msg_txt, intent="reminder", is_reminder=True)
            conv.reminder_sent = True
            conv.reminder_sent_at = datetime.now(timezone.utc)
            db.add(
                ReminderJob(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    status="sent",
                    scheduled_for=datetime.now(timezone.utc),
                    sent_at=datetime.now(timezone.utc),
                )
            )
            _add_timeline(db, conv.awb, "agent", "REMINDER_SENT", "Sent single no-reply reminder")
            if escalate_after_reminder:
                self._escalate_no_reply(db, conv)
            db.commit()
            db.refresh(msg)
            return [msg]

        if escalate_after_reminder and conv.reminder_sent:
            self._escalate_no_reply(db, conv)
            db.commit()
        return []

    @staticmethod
    def _escalate_no_reply(db: Session, conv: Conversation) -> None:
        conv.status = "handed_to_ops"
        conv.state = "handed_to_ops"
        conv.needs_human = True
        conv.escalation_reason = "no_reply"
        conv.outcome_action = "no_reply"
        conv.resolved_at = datetime.now(timezone.utc)
        _record_outcome(db, conv, "no_reply", {"reminder_sent": True, "handed_to_ops": True}, confirmed=False)
        _add_timeline(db, conv.awb, "agent", "HANDED_TO_OPS", "No reply after single reminder; handed to operations desk")


def _record_outcome(db: Session, conv: Conversation, action: str, payload: dict[str, Any], confirmed: bool) -> None:
    existing = db.query(ExtractedOutcome).filter(ExtractedOutcome.conversation_id == conv.id).first()
    if existing is None:
        db.add(
            ExtractedOutcome(
                conversation_id=conv.id,
                awb=conv.awb,
                action=action,
                payload=payload,
                confirmed_by_customer=confirmed,
            )
        )
    else:
        existing.action = action
        existing.payload = payload
        existing.confirmed_by_customer = confirmed

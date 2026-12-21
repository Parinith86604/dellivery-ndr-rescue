from typing import Any


def _tone_prefix(brand: str, tone: str, lang: str) -> str:
    if tone == "concise":
        return f"[{brand}] "
    if tone == "professional":
        return f"Dellivery Support ({brand}): " if lang == "en" else f"{brand} — Dellivery: "
    return ""


def greeting_message(
    *,
    reason_code: str,
    brand: str,
    customer_name: str,
    cod_amount: int,
    language: str,
    tone: str = "warm",
    custom_greeting: str | None = None,
) -> str:
    prefix = _tone_prefix(brand, tone, language)
    if custom_greeting:
        return f"{prefix}{custom_greeting}"

    if reason_code in ("CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED"):
        msgs = {
            "en": f"{prefix}Hi {customer_name}, we missed delivering your {brand} order today. Would you like us to schedule a fresh delivery attempt (today to 3 days ahead, excluding Sunday, in morning/afternoon/evening slot)?",
            "hinglish": f"{prefix}Namaste {customer_name}, aapka {brand} order aaj deliver nahi ho paya. Kya hum agle 3 dinon mein (Sunday chhodkar) morning, afternoon ya evening slot mein re-attempt schedule karein?",
            "hi": f"{prefix}नमस्ते {customer_name}, आज आपका {brand} ऑर्डर डिलीवर नहीं हो सका। क्या हम अगले 3 दिनों के भीतर (रविवार छोड़कर) सुबह, दोपहर या शाम के स्लॉट में पुनः प्रयास शेड्यूल करें?",
            "ta": f"{prefix}வணக்கம் {customer_name}, உங்கள் {brand} ஆர்டரை இன்று வழங்க முடியவில்லை. அடுத்த 3 நாட்களுக்குள் (ஞாயிறு தவிர்த்து) காலை, மதியம் அல்லது மாலை நேரத்தில் மறு-விநியோகம் அமைக்கலாமா?",
        }
        return msgs.get(language, msgs["en"])

    if reason_code == "ADDRESS_ISSUE":
        msgs = {
            "en": f"{prefix}Hi {customer_name}, our courier had trouble finding the address for your {brand} order. Please share your complete address (house/flat number, street, nearby landmark, and 6-digit pincode).",
            "hinglish": f"{prefix}Namaste {customer_name}, aapke {brand} order ka address verify nahi ho paya. Kripya apna poora pata (house/flat number, landmark aur 6-digit pincode) share karein.",
            "hi": f"{prefix}नमस्ते {customer_name}, आपके {brand} ऑर्डर का पता सही से नहीं मिल सका। कृपया पूरा पता (मकान/फ्लैट नंबर, नज़दीकी लैंडमार्क और 6 अंकों का पिनकोड) साझा करें।",
            "ta": f"{prefix}வணக்கம் {customer_name}, உங்கள் {brand} ஆர்டரின் முகவரியை கண்டுபிடிக்க முடியவில்லை. தயவுசெய்து முழு முகவரி (வீடு/பிளாட் எண், அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு) அனுப்பவும்.",
        }
        return msgs.get(language, msgs["en"])

    if reason_code == "COD_NOT_READY":
        amt = f"₹{cod_amount}" if cod_amount else "your order"
        msgs = {
            "en": f"{prefix}Hi {customer_name}, your {brand} COD order ({amt}) could not be completed as cash was not ready. Would you like to switch to online prepaid payment so we can send a payment link?",
            "hinglish": f"{prefix}Namaste {customer_name}, aapke {brand} COD order ({amt}) ke liye cash ready nahi tha. Kya aap online prepaid payment par switch karna chahenge? Hum payment link bhej sakte hain.",
            "hi": f"{prefix}नमस्ते {customer_name}, आपके {brand} COD ऑर्डर ({amt}) के लिए नकद उपलब्ध नहीं था। क्या आप ऑनलाइन प्रीपेड भुगतान पर स्विच करना चाहेंगे ताकि हम भुगतान लिंक भेज सकें?",
            "ta": f"{prefix}வணக்கம் {customer_name}, உங்கள் {brand} COD ஆர்டர் ({amt}) பணம் தயாராக இல்லாததால் வழங்க முடியவில்லை. ஆன்லைன் ப்ரீபெய்ட் கட்டணத்திற்கு மாற்றவா? நாங்கள் கட்டண இணைப்பை அனுப்பலாம்.",
        }
        return msgs.get(language, msgs["en"])

    # CUSTOMER_REFUSED
    msgs = {
        "en": f"{prefix}Hi {customer_name}, your {brand} shipment was marked refused at delivery. Would you still like a delivery re-attempt, or should we confirm a return (RTO)?",
        "hinglish": f"{prefix}Namaste {customer_name}, aapka {brand} order delivery par refuse mark hua hai. Kya aap dubara delivery chahte hain ya hum isse return (RTO) mark kar dein?",
        "hi": f"{prefix}नमस्ते {customer_name}, आपका {brand} ऑर्डर डिलीवरी के समय अस्वीकृत चिह्नित हुआ है। क्या आप पुनः डिलीवरी चाहेंगे या हम इसे वापस (RTO) कर दें?",
        "ta": f"{prefix}வணக்கம் {customer_name}, உங்கள் {brand} ஆர்டர் டெலிவரியில் மறுக்கப்பட்டதாக குறிக்கப்பட்டுள்ளது. மறுபடியும் டெலிவரி வேண்டுமா அல்லது ஆர்டரை திருப்பி (RTO) அனுப்பலாமா?",
    }
    return msgs.get(language, msgs["en"])


def slot_label(slot: str, lang: str) -> str:
    table = {
        "morning": {"en": "morning", "hinglish": "subah (morning)", "hi": "सुबह", "ta": "காலை"},
        "afternoon": {"en": "afternoon", "hinglish": "dopahar (afternoon)", "hi": "दोपहर", "ta": "மதியம்"},
        "evening": {"en": "evening", "hinglish": "shaam (evening)", "hi": "शाम", "ta": "மாலை"},
    }
    return table.get(slot, {}).get(lang, slot)


def opt_out_confirmation(lang: str) -> str:
    msgs = {
        "en": "You have been opted out. We will not send any further messages about this shipment.",
        "hinglish": "Aapko opt-out kar diya gaya hai. Ab is shipment ke baare mein koi aur message nahi bheja jayega.",
        "hi": "आपको ऑप्ट-आउट कर दिया गया है। अब इस शिपमेंट के बारे में कोई और संदेश नहीं भेजा जाएगा।",
        "ta": "நீங்கள் விலக்கப்பட்டுள்ளீர்கள் (opt-out). இந்த ஆர்டர் குறித்து இனி எந்த செய்தியும் அனுப்பப்படாது.",
    }
    return msgs.get(lang, msgs["en"])


def abuse_escalation_reply(lang: str, escalation_contact: str = "support@dellivery.in") -> str:
    msgs = {
        "en": f"I understand your frustration and apologise for the inconvenience. I am escalating this to our operations desk ({escalation_contact}) so a specialist can assist you.",
        "hinglish": f"Asamidha ke liye maafi chahte hain. Main aapki baat hamari operations team ({escalation_contact}) ko handover kar raha hoon taaki woh aapki madad kar sakein.",
        "hi": f"असुविधा के लिए क्षमा चाहते हैं। मैं यह मामला हमारी ऑपरेशंस टीम ({escalation_contact}) को सौंप रहा हूँ ताकि वे आपकी सहायता कर सकें।",
        "ta": f"சிரமத்திற்கு மன்னிக்கவும். உங்கள் விவரத்தை எங்கள் செயல்பாட்டு குழுவிற்கு ({escalation_contact}) அனுப்புகிறேன், அவர்கள் உங்களுக்கு உதவுவார்கள்.",
    }
    return msgs.get(lang, msgs["en"])


def no_promise_reply(lang: str, is_cod: bool = True) -> str:
    if lang == "hinglish":
        return "Maaf kijiye, hum koi discount, cashback ya refund offer nahi kar sakte. Aap chahein toh hum naya delivery slot schedule kar sakte hain, online prepaid link bhej sakte hain, ya order return (RTO) mark kar sakte hain."
    if lang == "hi":
        return "क्षमा कीजिए, हम कोई छूट या रिफंड नहीं दे सकते। आप चाहें तो हम नया डिलीवरी स्लॉट शेड्यूल कर सकते हैं, ऑनलाइन भुगतान कर सकते हैं, या ऑर्डर वापस (RTO) कर सकते हैं।"
    if lang == "ta":
        return "மன்னிக்கவும், எந்த தள்ளுபடியோ பணம் திருப்பி தருவதோ வழங்க முடியாது. நீங்கள் விரும்பினால் மறு-விநியோகம், ஆன்லைன் கட்டணம் அல்லது ஆர்டரை திருப்பி அனுப்ப (RTO) ஏற்பாடு செய்யலாம்."
    return "I cannot offer any discount, refund, or fee waiver. I can help you schedule a delivery re-attempt, switch to online prepaid payment, or cancel and return (RTO) the shipment."


def off_topic_redirect_reply(lang: str, reason_code: str) -> str:
    msgs = {
        "en": "I can only help with your Dellivery shipment delivery. Please let me know how you would like to proceed with your delivery (for example, a preferred delivery date and morning/afternoon/evening slot).",
        "hinglish": "Main sirf aapke Dellivery order ki delivery mein madad kar sakta hoon. Kripya batayein aap delivery kab (date aur morning/afternoon/evening slot) ya kaise lena chahenge?",
        "hi": "मैं केवल आपके Dellivery ऑर्डर की डिलीवरी में सहायता कर सकता हूँ। कृपया बताएं कि आप डिलीवरी के लिए कौन-सा दिन और समय (सुबह/दोपहर/शाम) चुनना चाहेंगे?",
        "ta": "உங்கள் Dellivery ஆர்டர் விநியோகத்தில் மட்டுமே என்னால் உதவ முடியும். உங்கள் டெலிவரிக்கு எந்த நாளும் நேரமும் (காலை/மதியம்/மாலை) வசதியாக இருக்கும் எனத் தெரிவிக்கவும்.",
    }
    return msgs.get(lang, msgs["en"])


def reminder_message(lang: str, brand: str) -> str:
    msgs = {
        "en": f"Quick reminder regarding your {brand} shipment: please reply with your preference so we can prevent return-to-origin, or reply STOP to opt out.",
        "hinglish": f"Aapke {brand} order ke liye ek reminder: kripya apni pasand batayein taaki order wapas na jaye, ya band karne ke liye STOP likhein.",
        "hi": f"आपके {brand} ऑर्डर के लिए एक अनुस्मारक: कृपया अपना उत्तर साझा करें ताकि ऑर्डर वापस न जाए, या रोकने के लिए STOP लिखें।",
        "ta": f"உங்கள் {brand} ஆர்டருக்கான நினைவூட்டல்: ஆர்டர் திரும்பச் செல்வதைத் தவிர்க்க உங்கள் விருப்பத்தைத் தெரிவிக்கவும், அல்லது நிறுத்த STOP என அனுப்பவும்.",
    }
    return msgs.get(lang, msgs["en"])


def reattempt_confirm_prompt(date_str: str, slot: str, lang: str) -> str:
    s_lbl = slot_label(slot, lang)
    msgs = {
        "en": f"Please confirm: schedule re-attempt on {date_str} in the {s_lbl} slot?",
        "hinglish": f"Kripya confirm karein: kya main {date_str} ko {s_lbl} mein re-attempt schedule kar doon?",
        "hi": f"कृपया पुष्टि करें: क्या हम {date_str} को {s_lbl} स्लॉट में पुनः डिलीवरी शेड्यूल करें?",
        "ta": f"தயவுசெய்து உறுதிப்படுத்தவும்: {date_str} அன்று {s_lbl} நேரத்தில் மறு-விநியோகம் அமைக்கலாமா?",
    }
    return msgs.get(lang, msgs["en"])


def reattempt_done_reply(date_str: str, slot: str, lang: str) -> str:
    s_lbl = slot_label(slot, lang)
    msgs = {
        "en": f"Confirmed! Your re-attempt has been scheduled for {date_str} ({s_lbl}).",
        "hinglish": f"Confirm ho gaya! Aapka delivery re-attempt {date_str} ({s_lbl}) ke liye schedule kar diya gaya hai.",
        "hi": f"पुष्टि हो गई! आपकी पुनः डिलीवरी {date_str} ({s_lbl}) के लिए शेड्यूल कर दी गई है।",
        "ta": f"உறுதி செய்யப்பட்டது! உங்கள் மறு-விநியோகம் {date_str} ({s_lbl}) அன்று அமைக்கப்பட்டுள்ளது.",
    }
    return msgs.get(lang, msgs["en"])


def address_confirm_prompt(line1: str, landmark: str, city: str, pincode: str, lang: str) -> str:
    msgs = {
        "en": f"Please confirm your updated address: {line1}, Landmark: {landmark}, {city} - {pincode}. Is this correct?",
        "hinglish": f"Kripya apna naya pata confirm karein: {line1}, Landmark: {landmark}, {city} - {pincode}. Kya yeh sahi hai?",
        "hi": f"कृपया अपना अपडेट किया गया पता पुष्टि करें: {line1}, लैंडमार्क: {landmark}, {city} - {pincode}। क्या यह सही है?",
        "ta": f"உங்கள் புதுப்பிக்கப்பட்ட முகவரியை உறுதிப்படுத்தவும்: {line1}, அடையாளம்: {landmark}, {city} - {pincode}. இது சரியா?",
    }
    return msgs.get(lang, msgs["en"])


def address_done_reply(line1: str, pincode: str, lang: str) -> str:
    msgs = {
        "en": f"Your delivery address has been updated in our system ({line1}, {pincode}).",
        "hinglish": f"Aapka delivery address update kar diya gaya hai ({line1}, {pincode}).",
        "hi": f"आपका डिलीवरी पता अपडेट कर दिया गया है ({line1}, {pincode})।",
        "ta": f"உங்கள் டெலிவரி முகவரி புதுப்பிக்கப்பட்டது ({line1}, {pincode}).",
    }
    return msgs.get(lang, msgs["en"])


def prepaid_confirm_prompt(cod_amount: int, lang: str) -> str:
    amt = f"₹{cod_amount}" if cod_amount else "the order amount"
    msgs = {
        "en": f"Please confirm: switch your COD order ({amt}) to online prepaid and send the payment link?",
        "hinglish": f"Kripya confirm karein: kya main aapke COD order ({amt}) ko online prepaid par switch karke payment link bhej doon?",
        "hi": f"कृपया पुष्टि करें: क्या हम आपके COD ऑर्डर ({amt}) को ऑनलाइन प्रीपेड में बदलकर भुगतान लिंक भेज दें?",
        "ta": f"தயவுசெய்து உறுதிப்படுத்தவும்: உங்கள் COD ஆர்டரை ({amt}) ஆன்லைன் ப்ரீபெய்டுக்கு மாற்றி கட்டண இணைப்பை அனுப்பலாமா?",
    }
    return msgs.get(lang, msgs["en"])


def prepaid_done_reply(payment_link: str | None, lang: str) -> str:
    link_part = f" Payment link: {payment_link}" if payment_link else ""
    msgs = {
        "en": f"Your order has been switched to prepaid.{link_part}",
        "hinglish": f"Aapka order prepaid par switch ho gaya hai.{link_part}",
        "hi": f"आपका ऑर्डर प्रीपेड में बदल दिया गया है।{link_part}",
        "ta": f"உங்கள் ஆர்டர் ப்ரீபெய்டுக்கு மாற்றப்பட்டுள்ளது.{link_part}",
    }
    return msgs.get(lang, msgs["en"])


def rto_confirm_prompt(lang: str) -> str:
    msgs = {
        "en": "Understood, no problem at all. Please confirm if you would like us to cancel this shipment and mark it for return (RTO).",
        "hinglish": "Samajh gaya, koi baat nahi. Kripya confirm karein: kya hum is shipment ko cancel karke return (RTO) mark kar dein?",
        "hi": "समझ गया, कोई बात नहीं। कृपया पुष्टि करें कि क्या हम इस ऑर्डर को रद्द करके वापस (RTO) कर दें?",
        "ta": "புரிந்தது, பரவாயில்லை. இந்த ஆர்டரை ரத்து செய்து திருப்பி (RTO) அனுப்ப உறுதிப்படுத்தவா?",
    }
    return msgs.get(lang, msgs["en"])


def rto_done_reply(lang: str) -> str:
    msgs = {
        "en": "Your return (RTO) has been confirmed. Thank you for letting us know.",
        "hinglish": "Aapka return (RTO) confirm kar diya gaya hai. Batane ke liye dhanyavaad.",
        "hi": "आपकी वापसी (RTO) की पुष्टि हो गई है। जानकारी देने के लिए धन्यवाद।",
        "ta": "உங்கள் ஆர்டர் திருப்பி அனுப்புதல் (RTO) உறுதி செய்யப்பட்டது. நன்றி.",
    }
    return msgs.get(lang, msgs["en"])


def bad_pincode_reply(bad_pin: str, serviceable: bool, lang: str) -> str:
    if len(bad_pin) != 6 or not bad_pin.isdigit():
        msgs = {
            "en": f"The pincode '{bad_pin}' looks incomplete (must be 6 digits). Please share the correct 6-digit pincode.",
            "hinglish": f"Pincode '{bad_pin}' adhoora lag raha hai (6 digits hona chahiye). Kripya sahi 6-digit pincode batayein.",
            "hi": f"पिनकोड '{bad_pin}' अधूरा लग रहा है (6 अंकों का होना चाहिए)। कृपया सही 6 अंकों का पिनकोड बताएं।",
            "ta": f"பின்கோடு '{bad_pin}' முழுமையற்றதாக உள்ளது (6 இலக்கங்கள் வேண்டும்). சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
        }
        return msgs.get(lang, msgs["en"])

    msgs = {
        "en": f"Sorry, pincode {bad_pin} is currently not serviceable for delivery. Please provide an alternate serviceable 6-digit pincode.",
        "hinglish": f"Maaf kijiye, pincode {bad_pin} abhi serviceable nahi hai. Kripya koi doosra serviceable 6-digit pincode batayein.",
        "hi": f"क्षमा कीजिए, पिनकोड {bad_pin} वर्तमान में सेवा योग्य नहीं है। कृपया कोई अन्य सेवा योग्य 6 अंकों का पिनकोड बताएं।",
        "ta": f"மன்னிக்கவும், {bad_pin} பின்கோடுக்கு தற்போது டெலிவரி சேவை இல்லை. தயவுசெய்து வேறு சரியான 6 இலக்க பின்கோடைத் தரவும்.",
    }
    return msgs.get(lang, msgs["en"])

"""Topic prediction for the optional retrieval topic filter: a keyword map, no model.

The map was written from the CORPUS ONLY (doc titles, headings and frontmatter `topic`), and
committed before any eval question was read in slice 4 (docs/plans/rag.md, slice 4 design).
Each entry is a word or phrase taken from a title or heading, or a plain synonym of one, and
maps to the topics of every clinic doc whose title/heading contains it. Example: "fee" occurs
in "Fee Schedule 2027" (pricing), "Late cancellation fee", "Fees" (Children and Minors) and
"Fees and policies" (Telehealth), all `policies`, so fee words map to {pricing, policies}.

Third-party material (partner-lab-brochure.pdf) is not used: it is never gold evidence.

Deliberately left out: words whose headings span most topics and would only widen the filter,
e.g. "physio"/"physiotherapy" (services, pricing, prep, insurance, policies) and "visit".

Prediction = the union of the topic sets of every entry that matches the question. No match,
or a union wider than MAX_TOPICS, means no confident prediction: return None and do not filter.
The filter is hard (a chunk outside the predicted topics can never be returned), so a wrong
prediction loses the answer; run_retrieval measures how often that happens.
"""
import re

from knowledge.loaders import TOPICS

# A union wider than this is too spread out to be worth a hard filter.
MAX_TOPICS = 3

_PR = frozenset({"pricing", "policies"})

# (regex on the lowercased question, topics). Patterns match at a word start; a trailing \w*
# lets one stem cover plurals and verb forms.
_TOPIC_PATTERNS: list[tuple[str, frozenset[str]]] = [
    # Fee Schedule 2027 (pricing); fee headings in Appointment Policies, Children and Minors,
    # Telehealth (policies).
    (r"\bfees?\b", _PR),
    (r"\bcost\w*", _PR),
    (r"\bpric\w*", _PR),
    (r"\bhow much\b", _PR),
    (r"\bcharg\w*", _PR),
    (r"\bexpensive\b", _PR),
    # Insurance Plans (insurance): Plans we accept / do not accept, Physiotherapy coverage,
    # Copays and deductibles, Questions about a claim.
    (r"\binsur\w*", frozenset({"insurance"})),
    (r"\bcoverage\b|\bcovered\b|\bcover\b", frozenset({"insurance"})),
    (r"\bco-?pays?\b", frozenset({"insurance"})),
    (r"\bdeductibles?\b", frozenset({"insurance"})),
    (r"\bclaims?\b", frozenset({"insurance"})),
    # Payments and Billing (policies): Payment methods, Self-pay discount, Payment plans,
    # Statements, Billing questions and disputes.
    (r"\bpay\w*|\bself-pay\b", frozenset({"policies"})),
    (r"\bbill\w*", frozenset({"policies"})),
    (r"\bdiscount\w*", frozenset({"policies"})),
    (r"\bstatements?\b", frozenset({"policies"})),
    (r"\bdisput\w*", frozenset({"policies"})),
    # Appointment Policies (policies): Cancelling or rescheduling, Late cancellation fee,
    # Missed appointments (no-shows), Arriving late, Running late on our side.
    (r"\bcancel\w*", frozenset({"policies"})),
    (r"\breschedul\w*", frozenset({"policies"})),
    (r"\bno[- ]shows?\b", frozenset({"policies"})),
    (r"\bmiss(ed)?\b.*\bappointment", frozenset({"policies"})),
    (r"\blate\b", frozenset({"policies"})),
    # "Booking appointments" (handbook, general) + Appointment Policies (policies).
    (r"\bappointments?\b|\bbook\w*", frozenset({"general", "policies"})),
    # Children and Minors (policies): Consent and accompanying adults, Privacy for teenagers,
    # Services for children, Physiotherapy for young people.
    (r"\bchild\w*|\bkids?\b|\bteen\w*|\bminors\b|\byoung people\b", frozenset({"policies"})),
    (r"\b(my )?(son|daughter)\b", frozenset({"policies"})),
    (r"\bconsent\w*", frozenset({"policies"})),
    # Privacy: Children and Minors (policies), handbook "Privacy" (general).
    (r"\bprivacy\b|\bprivate\b|\bconfidential\w*", frozenset({"policies", "general"})),
    # Medical Records Requests (policies); "Transferring your records" (New Patient
    # Registration, general); "Vaccine records" (Vaccinations, services).
    (r"\brecords?\b", frozenset({"policies", "general", "services"})),
    # Telehealth Visits (policies); "Telehealth" (services overview); "Office and telehealth
    # visits" (fee schedule, pricing).
    (r"\btelehealth\b|\bvideo\b|\bvirtual\w*|\bonline (visit|appointment)", frozenset({"policies", "services", "pricing"})),
    # Hours and Locations (general): Opening hours, Lab collection hours, Parking and access,
    # Riverside Clinic, Main Clinic, Holiday closures, When we are closed.
    (r"\bhours?\b|\bopen\w*|\bclos\w*", frozenset({"general"})),
    (r"\bholiday\w*|\bweekends?\b|\bsaturdays?\b|\bsundays?\b|\bchristmas\b", frozenset({"general"})),
    (r"\bpark\w*|\bwheelchair\b|\bdirections\b|\baddress\b|\bwhere (are|is) (you|the clinic)\b|\blocated\b",
     frozenset({"general"})),
    (r"\briverside\b|\bmain clinic\b", frozenset({"general"})),
    # "Your location during the visit" (Telehealth, policies) + Hours and Locations (general).
    (r"\blocations?\b", frozenset({"general", "policies"})),
    # New Patient Registration (general): Who counts as a new patient, How to register,
    # Patient portal.
    (r"\bnew patients?\b|\bregist\w*|\bsign up\b|\bportal\b", frozenset({"general"})),
    # Patient handbook (general): Your care team, Prescription renewals, Test results,
    # After-hours care, Language and accessibility, Your rights / responsibilities,
    # Compliments and complaints.
    (r"\bprescriptions?\b|\brefill\w*|\brenew\w*", frozenset({"general"})),
    (r"\bafter[- ]hours\b|\bnight\b", frozenset({"general"})),
    (r"\blanguages?\b|\binterpret\w*|\btranslat\w*|\baccessib\w*", frozenset({"general"})),
    (r"\bcomplain\w*|\bcompliment\w*|\bfeedback\b|\brights\b|\bresponsibilit\w*", frozenset({"general"})),
    (r"\bcare team\b|\bnurses?\b", frozenset({"general"})),
    # "Test results" (handbook, general) + "Results" (Preparing for Fasting Blood Tests, prep).
    (r"\bresults?\b", frozenset({"general", "prep"})),
    # Preparing for Fasting Blood Tests (prep): How long to fast, What you can and cannot have,
    # Medications, On the day.
    (r"\bfast\w*", frozenset({"prep"})),
    (r"\bblood ?(tests?|work|draw)\b", frozenset({"prep"})),
    (r"\bmedications?\b|\bmeds\b|\bmedicines?\b", frozenset({"prep"})),
    (r"\b(eat|drink)\w*|\bwater\b|\bcoffee\b|\bfood\b", frozenset({"prep"})),
    # Your First Physiotherapy Visit (prep): Before your visit, What to wear, What happens
    # during the assessment, Arrive early.
    (r"\bwear\w*|\bclothes\b|\bclothing\b", frozenset({"prep"})),
    (r"\bassessments?\b", frozenset({"prep"})),
    (r"\barriv\w* early\b|\bfirst (physio\w* )?visit\b", frozenset({"prep"})),
    # "What to bring" (Insurance Plans, insurance) and "What to bring to your first visit"
    # (New Patient Registration, general).
    (r"\bbring\b", frozenset({"insurance", "general"})),
    # Aftercare for Minor Procedures (prep): The first 48 hours, Pain, Stitch removal, Signs of
    # infection, Scars.
    (r"\baftercare\b|\bstitch\w*|\bsutures?\b|\binfect\w*|\bscars?\b|\bwound\w*|\bpain\w*",
     frozenset({"prep"})),
    # "Minor procedures" (fee schedule pricing, services overview services) + Aftercare (prep).
    (r"\bprocedures?\b", frozenset({"pricing", "services", "prep"})),
    # Laboratory: "Laboratory services" (services), "Laboratory and diagnostics" (pricing),
    # "Lab collection hours" (general).
    (r"\blab\b|\blabs\b|\blaborator\w*", frozenset({"services", "pricing", "general"})),
    # Vaccinations (services): Seasonal flu shots, Routine adult vaccines, Travel vaccines.
    (r"\bvaccin\w*|\bimmuni[sz]\w*|\bshots?\b|\bflu\b|\bjabs?\b|\btravel\w*", frozenset({"services"})),
    # Services at Maple Grove Family Clinic (services): Family practice, Services we do not
    # provide.
    (r"\bservices?\b|\boffer\w*|\bprovide\w*", frozenset({"services"})),
    (r"\bfamily (practice|doctor|physician)\b", frozenset({"services"})),
    # Emergency: "Services we do not provide" (services) and "After-hours care" (general).
    (r"\bemergenc\w*|\burgent\w*", frozenset({"services", "general"})),
]

TOPIC_PATTERNS: list[tuple[re.Pattern[str], frozenset[str]]] = [
    (re.compile(p), topics) for p, topics in _TOPIC_PATTERNS
]

for _p, _topics in TOPIC_PATTERNS:
    assert _topics <= TOPICS, (_p.pattern, _topics)


def matched_topics(question: str) -> set[str]:
    """Union of the topics of every keyword entry that matches (empty set: no match)."""
    q = question.lower()
    out: set[str] = set()
    for pattern, topics in TOPIC_PATTERNS:
        if pattern.search(q):
            out |= topics
    return out


def predict_topics(question: str) -> set[str] | None:
    """Predicted topic set for a question, or None when there is no confident prediction.

    None (no filter) when nothing matches or the union spans more than MAX_TOPICS topics.
    """
    topics = matched_topics(question)
    if not topics or len(topics) > MAX_TOPICS:
        return None
    return topics

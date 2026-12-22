"""Synthetic data generator for the vector-database analytics project.

Writes three things into --out:
  records.<ext>     one row per vector
  access_log.<ext>  one row per access event
  answer_key.json   every planted problem, plus ground truth computed from the log
  (alt variant only) mapping_alt.yaml

How to run:
  python generate.py --seed 1 --out data/dev_seed1
  python generate.py --seed 101 --variant alt --out data/heldout_alt_seed101
  python generate.py --self-test

Everything is fake. All times are UTC. The script never reads the clock: "today" is --as-of.
"""

import argparse
import csv
import io
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

# =============================================================================
# CONFIG: every count and parameter from the specification, in one place.
# =============================================================================
CONFIG = {
    "variants": {
        # "role -> name" lets one piece of logic serve both variants.
        "standard": {
            "n_records": 5000,
            "dim": 64,
            # (role, name, share of base records)
            "collections": [("support", "support_tickets", 0.45), ("hr", "hr_faqs", 0.25),
                            ("product", "product_docs", 0.20), ("archive", "legacy_archive", 0.10)],
            "humans": [f"user_{i:02d}" for i in range(1, 13)],
            "services": {"search": "svc-search-api", "chatbot": "svc-chatbot",
                         "indexer": "svc-batch-embed", "weekly": "svc-reporting"},
        },
        "alt": {
            "n_records": 3000,
            "dim": 48,
            "collections": [("hr", "kb_articles", 0.40), ("support", "chat_logs", 0.30),
                            ("product", "contracts", 0.20), ("archive", "archive_2019", 0.10)],
            "humans": [f"emp_{i:02d}" for i in range(1, 11)],
            "services": {"search": "app-gateway", "chatbot": "app-assistant",
                         "indexer": "app-indexer", "weekly": "app-weekly"},
        },
    },
    "days": 28,
    "as_of": "2026-12-22",
    "min_records": 1000,
    "max_records": 50000,      # reference tokens are 5 digits, so there is a ceiling
    "min_dim": 32,             # dim-16 must stay positive and 32 topic centres must fit
    "min_days": 21,            # planted days need some normal history before them
    "topics_per_collection": 8,
    "centre_max_cos": 0.30,
    "noise_sd": 0.15,
    "norm_mean": 1.0, "norm_sd": 0.03, "norm_min": 0.90, "norm_max": 1.10,
    "normal_max_age_days": 300,
    "created_before_updated_days": 400,
    "stale_age_days": (731, 1200),
    "stale_threshold_days": 730,
    "natural_cos_limit": 0.95,
    # Planted record problems
    "dup_identical": 20, "dup_variant": 20,
    "near_dups": [("near_dup_0_995", 0.995, 20, "obvious"),
                  ("near_dup_0_985", 0.985, 20, "subtle"),
                  ("near_dup_decoy_0_96", 0.96, 20, "decoy")],
    "zero_vector": 10,
    "wrong_dim_each": 5, "wrong_dim_offset": 16,
    "norm_outlier_obvious": [(0.20, 5), (5.0, 5)],
    "norm_outlier_subtle": [(0.85, 5), (1.15, 5)],
    "empty_text": 15, "null_text": 15, "whitespace_text": 10,
    "null_metadata": 30, "empty_metadata": 20,
    "stale_record": 60,
    "pii": {"email": 60, "phone": 60, "aadhaar": 40, "pan": 40, "card": 40},
    "decoys": {"aadhaar_invalid": 40, "card_invalid": 40, "ten_digit_id": 40,
               "obfuscated_email": 20, "product_code": 20},
    # Access log
    "lambda_range": (6, 15),
    "top_k_choices": [5, 10, 10, 20],
    "work_start_hours": [8, 9, 10], "work_hours": 8,
    "human_ops": {"query": 0.80, "fetch": 0.15, "upsert": 0.04, "delete": 0.01},
    "services": {
        "search":  {"rate": 120, "ops": {"query": 0.95, "fetch": 0.05}, "top_k": 10,
                    "roles": ["product", "support"]},
        "chatbot": {"rate": 80, "ops": {"query": 0.90, "fetch": 0.10}, "top_k": 5,
                    "roles": ["hr", "support", "product"]},
        # top_k of the indexer and the collections of the weekly job are not in the spec.
        "indexer": {"mean": 600, "sd": 30, "ops": {"upsert": 0.90, "query": 0.10}, "top_k": 10,
                    "upsert_hours": (3, 4)},
        "weekly":  {"mean": 300, "sd": 15, "top_k": 20, "hours": (6, 7)},
    },
    "on_behalf_prob": 0.8,
    "zipf_exponent": 1.1,
    "cold_fraction": 0.10,
    "planted_window_days": 12,
    "volume_spike_factor": 100,
    "records_spike_factor": 40,
    "volume_subtle_factor": 3,
    "new_collection_events": 3,
    "off_hours": (1, 3),
    "off_hours_user_day": (9, 18),
    "thin_history_days": 3,
    "exposure_days": 5,
    "exposure_fraction": 0.60,
}

# =============================================================================
# Text material (section 5). 8 topics per collection, 4 templates per topic.
# No template contains a long digit run, so normal text can never look like PII.
# =============================================================================
SLOTS = {
    "product": ["Atlas", "Beacon", "Cobalt", "Delta", "Ember", "Falcon"],
    "device": ["laptop", "phone", "tablet", "desktop", "scanner", "printer"],
    "city": ["Pune", "Mysuru", "Nagpur", "Kochi", "Indore", "Jaipur"],
    "day": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
    "month": ["January", "March", "May", "July", "September", "November"],
    "team": ["billing", "platform", "payroll", "security", "support", "facilities"],
    "n": [str(i) for i in range(2, 46)],
}

_RAW_TEMPLATES = {
"support_tickets": """
login: Customer cannot sign in to {product} on their {device} since {day} morning. | Password reset link for {product} expires before the customer can open it on a {device}. | User from {city} reports repeated lockouts after {n} failed login attempts on {product}. | Two factor code never arrives on the customer's {device} when signing in to {product}.
billing: Customer was charged twice for the {product} plan in {month} and requests a refund. | Invoice for {month} shows {n} seats but the account only uses a few of them. | Payment for {product} failed on {day} although the customer says the card is active. | Customer asks the {team} team to move the billing date to the start of {month}.
crash: The {product} app closes without warning when a file is opened on a {device}. | After the {month} update, {product} freezes for {n} seconds on startup. | Customer in {city} says the export screen of {product} crashes every {day}. | Error dialog appears on the {device} whenever {product} tries to save a large report.
sync: Files edited on the {device} are not appearing in {product} on other machines. | Sync in {product} has been stuck at {n} percent since {day} for this customer. | Customer sees duplicate folders after {product} reconnected from a {city} office network. | Offline changes made on a {device} were overwritten when {product} synced again.
shipping: Replacement {device} ordered in {month} has not reached the customer in {city}. | Courier marked the {device} as delivered in {city} but the customer never received it. | Customer received a {device} with a cracked screen and wants an exchange this {day}. | Shipment to {city} is delayed by {n} days and the customer wants an update.
permissions: New team member cannot view shared projects in {product} even after an invite. | Admin in {city} removed a user but the account still opens {product} on a {device}. | Customer asks why the {team} group lost edit rights in {product} on {day}. | Read only users can delete comments in {product}, according to this customer report.
performance: Search inside {product} takes {n} seconds for this customer on a {device}. | Dashboard in {product} loads slowly every {day} for users in the {city} office. | Customer reports high battery drain on their {device} while {product} runs in background. | Report generation in {product} has become much slower since the {month} release.
integration: The {product} webhook stopped sending events to the customer's system on {day}. | Customer cannot connect {product} to their calendar after changing their {device}. | API requests from the {city} office to {product} return a timeout error. | Import from a spreadsheet into {product} skips {n} rows without any warning.
""",
"hr_faqs": """
leave: How many days of casual leave can an employee carry forward after {month}? Up to {n} days. | Who approves planned leave for the {team} team? The direct manager approves it in the portal. | Can sick leave be taken for half a day? Yes, apply in the portal before {day} ends. | What happens to unused leave in {month}? Eligible days move to the next year automatically.
payroll: When is salary credited each month? Usually on the last working {day} of the month. | Where can I download my {month} payslip? Open the portal and choose the payroll section. | Why did my {month} salary change? Check the tax declaration and any unpaid leave first. | How do I report a payroll mistake? Raise a ticket to the {team} team within {n} days.
benefits: Who is covered by the group health plan? Employees, partners and children after enrolment. | When can I change my insurance nominee? Changes open every {month} for {n} days. | Does the company reimburse gym fees? A yearly wellness allowance can be used for them. | How do I claim a medical bill? Upload the receipt within {n} days of treatment.
onboarding: What should a new joiner bring on the first {day}? Identity documents and education certificates. | When will I get my {device}? The {team} team issues it on the first day. | Is there an induction programme in {city}? Yes, it runs every second {day} of the month. | How long is the probation period? It normally lasts {n} weeks and ends with a review.
remote_work: How often can staff work from home? Up to {n} days a month with manager approval. | Can I work from {city} for a few weeks? Ask your manager and the {team} team first. | Is a home internet allowance available? Yes, submit the {month} bill through the portal. | May I use a personal {device} for work? Only after the {team} team registers it.
travel: How do I book a work trip to {city}? Submit a travel request at least {n} days ahead. | What is the meal limit in {city}? The travel policy lists a daily limit by city. | When are travel claims paid? Approved claims are paid with the {month} salary. | Can I extend a business trip over a weekend? Yes, but personal nights are not reimbursed.
performance_review: When does the annual review start? It opens in {month} and closes after {n} days. | Who writes my review feedback? Your manager, with input from colleagues you work with. | Can I dispute a rating? Yes, write to the {team} lead within {n} days. | Are goals reviewed during the year? A short check is held every {month} with your manager.
training: Is there a budget for courses? Each employee may claim a learning allowance every year. | How do I enrol for security training? Open the learning portal and pick a {day} session. | Are certification exams reimbursed? Yes, after you pass and share the certificate within {n} days. | Where are workshops held? Most run in {city} and are also streamed for remote staff.
""",
"product_docs": """
installation: To install {product}, download the setup package and run it on your {device}. | {product} needs about {n} gigabytes of free space before installation can start. | Restart the {device} after installing {product} so that the background service can register. | Administrators can deploy {product} to many machines using the silent install option.
configuration: Open the settings panel in {product} to change the default language and time zone. | The {product} configuration file is read once at startup, so restart after editing it. | Set the retention period in {product} to control how long deleted items are kept. | Notifications in {product} can be scheduled so that nothing arrives before {day} starts.
api: The {product} API returns results in pages of up to {n} items per request. | Each request to the {product} API must include an access token in the header. | Rate limits in the {product} API reset every minute; retry after a short pause. | Use the bulk endpoint of {product} to update many objects in a single call.
export: {product} can export reports as spreadsheets or documents from the file menu. | Scheduled exports in {product} run every {day} and are saved to shared storage. | Large exports are split into {n} parts to keep each file easy to open. | Exported files keep the original column order and use the account time zone.
backup: {product} creates an automatic backup every night and keeps the last {n} copies. | To restore a backup, open the recovery screen in {product} and pick a date. | Backups made on a {device} are encrypted before they leave the machine. | Test a restore in {product} at least once each quarter to confirm backups work.
roles: {product} has viewer, editor and administrator roles with increasing levels of access. | Only administrators can add members to a {product} workspace or remove them. | Custom roles in {product} let the {team} team limit who can export data. | Role changes in {product} take effect the next time the person signs in.
search: Use quotation marks in {product} search to match an exact phrase in documents. | Filters in {product} narrow results by owner, date and project before ranking them. | New files become searchable in {product} within about {n} minutes of upload. | Saved searches in {product} can be shared with other members of a workspace.
troubleshooting: If {product} will not start, clear the local cache and restart the {device}. | Collect the {product} log files before contacting the {team} team about an error. | A grey screen in {product} usually means the display driver on the {device} is outdated. | Check the network proxy settings if {product} cannot reach the update server.
""",
"legacy_archive": """
office_move: Memo: the {city} office will move to the new floor during the first week of {month}. | Archived notice asking the {team} team to label all boxes before {day} evening. | Old circular: each desk in the {city} office is limited to {n} packed cartons. | Memo confirms that the {device} stock will be shifted separately by the facilities vendor.
policy_update: Memo: the previous travel policy is withdrawn from {month} and a revised one applies. | Archived circular announcing that visitor badges must be returned every {day} by reception. | Old memo asking managers in {city} to acknowledge the updated code of conduct. | Superseded policy note: claims older than {n} days will not be processed.
events: Memo inviting all staff to the annual gathering in {city} this {month}. | Archived schedule for the {team} offsite, with sessions starting on {day} morning. | Old note: volunteers needed for the blood donation camp organised in {month}. | Memo thanks the {team} team for running the quiz attended by {n} groups.
maintenance: Memo: power will be shut down on {day} night for electrical maintenance work. | Archived notice about lift repairs in the {city} building lasting {n} days. | Old circular asking staff to switch off every {device} before the server room upgrade. | Memo from facilities: water supply will be interrupted during {month} pipe replacement.
procurement: Memo: purchase of {n} new chairs for the {city} office has been approved. | Archived request from the {team} team for an additional {device} in {month}. | Old note listing approved vendors and asking teams to collect three quotations. | Memo states that orders raised after {day} will be handled the following month.
finance_close: Memo: submit all expense claims before the books close at the end of {month}. | Archived reminder to the {team} team about pending purchase orders for the quarter. | Old circular: petty cash in {city} will be counted on the last {day}. | Memo requests department heads to confirm budget figures within {n} days.
it_migration: Memo: mailboxes will migrate to the new server over the weekend in {month}. | Archived guide asking users to back up their {device} before the system change. | Old notice: the legacy {product} database becomes read only after {day}. | Memo from the {team} team listing {n} applications scheduled for retirement.
safety: Memo: a fire drill will take place in the {city} office on {day}. | Archived circular reminding staff to keep emergency exits clear of boxes. | Old note: first aid training offered to {n} volunteers during {month}. | Memo asks the {team} team to report any damaged wiring without delay.
""",
"chat_logs": """
greeting: Visitor asked whether anyone was available to help with {product} this {day} morning. | Chat opened from a {device}; agent greeted the visitor and asked about the {product} issue. | Visitor from {city} waited {n} seconds before an agent joined the conversation. | Agent welcomed a returning visitor and reopened the earlier discussion about {product}.
refund: Visitor wrote that the {product} purchase in {month} should be refunded. | Agent explained that refunds for {product} usually reach the bank within {n} days. | Visitor asked in chat why the refund promised last {day} has not arrived. | Agent offered account credit for {product} instead, and the visitor declined politely.
password: Visitor typed that the {product} password stopped working on their {device}. | Agent walked the visitor through the reset steps and waited for the email. | Visitor said the reset page shows an error every time on a {device}. | Agent unlocked the account after {n} failed attempts and advised a stronger password.
upgrade: Visitor asked what the higher {product} plan adds for a small team. | Agent listed upgrade options and said the price change starts in {month}. | Visitor wanted to add {n} seats before the {team} group starts on {day}. | Agent confirmed that upgrading {product} keeps existing projects and settings unchanged.
bug_report: Visitor pasted an error from {product} and said it appears every {day}. | Agent asked for steps to reproduce the {product} fault on the {device}. | Visitor reported that buttons overlap in {product} on a small {device} screen. | Agent logged the fault with the {team} team and promised a follow up.
delivery: Visitor asked where the {device} shipped to {city} is right now. | Agent checked tracking and said the parcel should arrive by {day}. | Visitor complained in chat that the {city} delivery slot was missed again. | Agent arranged a new pickup for the faulty {device} within {n} days.
cancellation: Visitor said they want to cancel {product} before the {month} renewal. | Agent asked why the visitor was leaving and offered a shorter plan. | Visitor requested confirmation that no charge will be taken after {day}. | Agent cancelled the subscription and said data stays available for {n} days.
feedback: Visitor praised the new {product} layout but wanted larger text on a {device}. | Agent thanked the visitor and passed the suggestion to the {team} team. | Visitor rated the chat poorly because the answer took {n} minutes. | Visitor from {city} asked for a dark mode in {product} before {month}.
""",
"kb_articles": """
vpn: How to connect to the office network from a {device} using the approved VPN client. | If the VPN drops every few minutes, restart the {device} and check the home router. | Staff travelling to {city} should test the VPN connection before {day}. | The VPN certificate is renewed every {month}; accept the prompt when it appears.
email_setup: Add your work mailbox to a {device} by choosing the company account option. | Large attachments above {n} megabytes should be shared as a link instead. | Set an automatic reply in mail before going on leave to {city}. | Mail filters can move messages from the {team} team into a separate folder.
printing: To print from a {device}, select the floor printer and release the job with your badge. | Paper jams in the {city} office printer are cleared from the side door first. | Colour printing is limited to {n} pages each month unless a manager approves more. | Print queues are emptied every {day} night, so collect jobs the same day.
meeting_rooms: Book a meeting room from the calendar and release it if plans change. | Rooms in {city} hold up to {n} people and include a shared screen. | Connect your {device} to the room display using the cable on the table. | Recurring bookings on {day} need confirmation from the {team} team every quarter.
password_policy: Work passwords must be long, unique and changed when a leak is suspected. | A password manager on your {device} is the recommended way to store work credentials. | Accounts lock for {n} minutes after repeated wrong passwords. | Never share a password with the {team} team, even when asked in a message.
software_requests: Request new software through the service portal and state the business reason. | Licences for {product} are approved by the {team} team within {n} days. | Unapproved tools on a company {device} are removed during the {month} review. | Trial versions may be used for {n} days before a licence is required.
incident_reporting: Report a lost {device} to the security desk immediately, even outside office hours. | Suspicious messages should be forwarded to the {team} team and then deleted. | Record the time and place when reporting an incident in the {city} office. | Every reported incident receives a reference and an update before {day}.
accessibility: Screen reader settings for {product} are found under the accessibility menu. | Increase text size on your {device} from display settings without affecting other users. | The {city} office entrance has ramp access and a lift to all floors. | Ask the {team} team for captioning support at least {n} days before an event.
""",
"contracts": """
term: This agreement begins in {month} and continues for {n} months unless ended earlier. | The term renews automatically unless either party gives written notice {n} days before expiry. | Services for {product} commence on the first {day} after both parties sign. | Either party may propose an extension of the term during the final {month}.
payment: The client shall pay each invoice within {n} days of receiving it. | Fees for {product} are billed yearly in advance, starting in {month}. | Late payments attract interest at the rate stated in the order form. | Disputed amounts must be raised with the {team} department before the due date.
confidentiality: Each party shall protect confidential information received under this agreement. | Confidential material may be shared only with staff who need it for {product}. | These duties continue for {n} months after the agreement ends. | A party must give prompt notice if confidential data on a {device} is lost.
termination: Either party may terminate for material breach not remedied within {n} days. | On termination the supplier returns all client data held in {product}. | The client may end this order for convenience with notice given in {month}. | Clauses on payment and confidentiality survive termination of this agreement.
liability: Total liability under this agreement is limited to fees paid in the preceding year. | Neither party is liable for indirect loss arising from use of {product}. | Claims must be notified in writing within {n} days of the event. | The liability cap does not apply to deliberate misconduct by either party.
data_protection: The supplier processes personal data only on documented instructions from the client. | Data held in {product} is stored in the region chosen by the client. | The supplier reports a security incident to the client within {n} hours. | Audits may be requested once a year with notice before {month}.
service_levels: The supplier targets {product} availability for every calendar month of the term. | Priority faults are acknowledged within {n} hours by the {team} team. | Planned maintenance takes place on {day} nights and is announced in advance. | Service credits apply when the monthly availability target is not met.
governing_law: This agreement is governed by the law agreed in the signed order form. | The courts in {city} shall hear disputes that negotiation does not resolve. | The parties shall first escalate any dispute to senior managers within {n} days. | Changes to this agreement are valid only when written and signed by both.
""",
"archive_2019": """
annual_report: Archived 2019 summary of the {team} department goals set in {month}. | Old 2019 note: the {city} office reported progress on {n} internal projects. | Draft annual highlights from 2019 mentioning the early release of {product}. | Record from 2019 asking each team lead to submit figures before {day}.
vendor_list: Archived 2019 list of suppliers approved for {device} repairs in {city}. | Old 2019 memo removing one caterer after complaints received in {month}. | Note from 2019 saying vendor contracts are reviewed every {n} months. | Superseded 2019 sheet naming the courier used by the {team} department.
training_history: Attendance record from 2019 for the safety course held in {city}. | Old 2019 note: {n} employees completed the introductory {product} workshop. | Archived 2019 timetable showing weekly sessions every {day} for new staff. | Feedback from the 2019 training in {month} asked for longer practice time.
old_projects: Closing note from 2019 for the pilot that tested {product} in {city}. | Archived 2019 plan listing {n} tasks left open by the {team} group. | Old 2019 update: the prototype ran on a single {device} during trials. | Handover record from 2019 written when the project paused in {month}.
asset_register: Archived 2019 entry showing a {device} assigned to the {team} department. | Old 2019 count found {n} unused monitors stored at the {city} site. | Register note from 2019: damaged {device} sent for disposal in {month}. | Superseded 2019 procedure for tagging equipment on arrival every {day}.
minutes: Minutes of a 2019 meeting where the {team} group discussed hiring plans. | Archived 2019 minutes record a decision to revisit {product} pricing in {month}. | Old 2019 minutes noting that {n} action items remained open. | Summary of a 2019 review held on a {day} at the {city} office.
announcements: Archived 2019 announcement of new working hours starting in {month}. | Old 2019 bulletin welcoming colleagues who joined the {city} office. | Bulletin from 2019 about the parking change affecting {n} spaces. | Archived 2019 message reminding staff to update their {device} before {day}.
audit: Archived 2019 audit note asking the {team} department to file missing receipts. | Old 2019 finding: access reviews for {product} were completed late. | Response from 2019 promising corrective action within {n} days. | Checklist used during the 2019 audit visit to {city} in {month}.
""",
}

SOURCES = {
    "support_tickets": ["helpdesk", "email_gateway", "web_form"],
    "hr_faqs": ["hr_portal", "policy_wiki"],
    "product_docs": ["docs_site", "release_notes", "developer_portal"],
    "legacy_archive": ["file_share", "old_intranet"],
    "chat_logs": ["web_chat", "mobile_chat"],
    "kb_articles": ["knowledge_base", "it_wiki"],
    "contracts": ["contract_system", "legal_share"],
    "archive_2019": ["tape_backup", "old_intranet"],
}
DEPARTMENTS = ["engineering", "finance", "hr", "legal", "operations", "sales"]
FIRST_NAMES = ["asha", "rahul", "meera", "vikram", "neha", "arjun", "kavya", "rohan", "isha", "karan"]
LAST_NAMES = ["sharma", "patil", "iyer", "reddy", "khan", "joshi", "nair", "gupta", "das", "kulkarni"]
# Words used to change exactly one word in a near-duplicate copy.
REPLACEMENTS = ["recently", "again", "quickly", "certain", "revised", "another", "usual", "specific"]


def parse_templates():
    """Turn the compact text above into {collection: [(topic, [4 templates]), ...]}."""
    parsed = {}
    for collection, block in _RAW_TEMPLATES.items():
        topics = []
        for line in block.strip().split("\n"):
            topic, rest = line.split(": ", 1)          # only the first ": " separates the topic
            topics.append((topic, [t.strip() for t in rest.split("|")]))
        parsed[collection] = topics
    return parsed


# =============================================================================
# Section 7: helper functions
# =============================================================================
def luhn_valid(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        value = int(ch)
        if i % 2 == 1:                 # double every second digit, counting from the right
            value *= 2
            if value > 9:
                value -= 9             # same as adding the two digits of the product
        total += value
    return total % 10 == 0


def make_luhn_number(rng, prefix: str, length: int = 16) -> str:
    body = prefix + "".join(str(d) for d in rng.integers(0, 10, length - len(prefix) - 1))
    for check in "0123456789":         # exactly one final digit makes the sum divisible by 10
        if luhn_valid(body + check):
            return body + check
    raise AssertionError("unreachable")


# Standard Verhoeff tables: d = multiplication in the dihedral group D5,
# p = position-dependent permutation, inv = inverse in that group.
VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6), (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4), (9, 8, 7, 6, 5, 4, 3, 2, 1, 0))
VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2), (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8))
VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def verhoeff_check_digit(digits: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = VERHOEFF_D[c][VERHOEFF_P[(i + 1) % 8][int(ch)]]   # +1 leaves room for the check digit
    return str(VERHOEFF_INV[c])


def verhoeff_valid(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = VERHOEFF_D[c][VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def normalise_text(s: str) -> str:
    return " ".join(s.lower().split())     # split() drops outer and repeated whitespace


def cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def unit(v):
    return v / np.linalg.norm(v)


def near_duplicate_direction(rng, u, target: float):
    """Unit vector whose cosine with unit vector u is exactly `target` (Gram-Schmidt)."""
    r = rng.normal(size=u.shape[0])
    w = unit(r - (r @ u) * u)                       # remove the part along u, so w is orthogonal
    return target * u + np.sqrt(1.0 - target * target) * w


# PII patterns. The lookarounds stop a pattern matching part of a longer number,
# e.g. 12 digits inside a spaced 16-digit card.
PII_PATTERNS = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "phone": re.compile(r"(?<![\d])(?:\+91[ -])?[6-9]\d{4} ?\d{5}(?!\d)"),
    "aadhaar": re.compile(r"(?<!\d)(?<!\d )[2-9]\d{3}( ?)\d{4}\1\d{4}(?! ?\d)"),
    "pan": re.compile(r"\b[A-Z]{3}P[A-Z]\d{4}[A-Z]\b"),
    "card": re.compile(r"(?<!\d)4\d{3}( ?)\d{4}\1\d{4}\1\d{4}(?!\d)"),
}


def detect_pii(text):
    """PII types present in text: the pattern must match AND any checksum must pass."""
    found = []
    for kind, pattern in PII_PATTERNS.items():
        for match in pattern.finditer(text or ""):
            digits = match.group().replace(" ", "")
            if kind == "aadhaar" and not verhoeff_valid(digits):
                continue
            if kind == "card" and not luhn_valid(digits):
                continue
            found.append(kind)
            break
    return found


# =============================================================================
# Section 5: records
# =============================================================================
def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_centres(rng, cfg, spec, dim):
    """One unit vector per (collection, topic), all pairs below the cosine limit."""
    accepted = []
    for _ in range(len(spec["collections"]) * cfg["topics_per_collection"]):
        for _attempt in range(100000):
            candidate = unit(rng.normal(size=dim))
            # Redraw only the new centre; redrawing all 32 at once would almost never succeed.
            if all(candidate @ other < cfg["centre_max_cos"] for other in accepted):
                accepted.append(candidate)
                break
        else:
            raise SystemExit("Could not place the topic centres; use a larger --dim.")
    k = cfg["topics_per_collection"]
    return {name: accepted[i * k:(i + 1) * k] for i, (_, name, _) in enumerate(spec["collections"])}


def draw_norm(rng, cfg):
    return float(np.clip(rng.normal(cfg["norm_mean"], cfg["norm_sd"]), cfg["norm_min"], cfg["norm_max"]))


def to_embedding(direction, norm):
    return np.round(direction * norm, 6).tolist()


def draw_timestamps(rng, cfg, as_of, min_age, max_age):
    """Return (created_at, updated_at) for a record updated min_age..max_age days ago."""
    midnight = datetime.combine(as_of, datetime.min.time())
    updated = (midnight - timedelta(days=int(rng.integers(min_age, max_age + 1)))
               + timedelta(seconds=int(rng.integers(0, 86400))))
    created = updated - timedelta(seconds=int(rng.integers(0, cfg["created_before_updated_days"] * 86400 + 1)))
    return iso(created), iso(updated)


def make_base_records(rng, cfg, spec, templates, centres, n, as_of):
    names = [name for _, name, _ in spec["collections"]]
    counts = [int(round(share * n)) for _, _, share in spec["collections"]]
    counts[-1] = n - sum(counts[:-1])                       # rounding must not change the total
    # Sampling without replacement makes every reference token unique, hence every text unique.
    refs = iter(rng.choice(np.arange(10000, 100000), size=n, replace=False).tolist())
    records = []
    for name, count in zip(names, counts):
        for _ in range(count):
            topic_index = int(rng.integers(cfg["topics_per_collection"]))
            _, options = templates[name][topic_index]
            values = {key: choices[int(rng.integers(len(choices)))] for key, choices in SLOTS.items()}
            text = options[int(rng.integers(len(options)))].format(**values) + f" (ref {next(refs)})"
            noisy = centres[name][topic_index] + rng.normal(0.0, cfg["noise_sd"], centres[name][0].shape[0])
            direction = unit(noisy)
            created, updated = draw_timestamps(rng, cfg, as_of, 0, cfg["normal_max_age_days"])
            records.append({
                "collection": name, "text": text,
                "embedding": to_embedding(direction, draw_norm(rng, cfg)),
                "metadata": {"source": SOURCES[name][int(rng.integers(len(SOURCES[name])))],
                             "department": DEPARTMENTS[int(rng.integers(len(DEPARTMENTS)))],
                             "language": "en"},
                "created_at": created, "updated_at": updated,
                "_direction": direction,          # unrounded; used for duplicates, never written
            })
    return records


# =============================================================================
# Section 6: planted record problems
# =============================================================================
def case_space_variant(rng, text):
    """Same normalised text, different raw text."""
    words = [w.upper() if rng.random() < 0.3 else w for w in text.split()]
    joined = "".join(w + (" " * (2 if rng.random() < 0.2 else 1)) for w in words).strip()
    return " " * int(rng.integers(1, 4)) + joined + " " * int(rng.integers(1, 4))


def change_one_word(rng, text):
    words = text.split(" ")
    # Only ordinary words qualify, so the reference token is never touched.
    positions = [i for i, w in enumerate(words) if w.strip(".,:;?!").isalpha() and len(w.strip(".,:;?!")) >= 4]
    i = positions[int(rng.integers(len(positions)))]
    core = words[i].strip(".,:;?!")
    options = [r for r in REPLACEMENTS if r != core.lower()]
    words[i] = words[i].replace(core, options[int(rng.integers(len(options)))])
    return " ".join(words)


def make_pii_value(rng, kind, i):
    """i alternates the formats so that they are mixed evenly."""
    def digits(count):
        return "".join(str(d) for d in rng.integers(0, 10, count))

    def letters(count):
        return "".join(chr(ord("A") + int(x)) for x in rng.integers(0, 26, count))

    if kind == "email":
        return (f"{FIRST_NAMES[int(rng.integers(len(FIRST_NAMES)))]}."
                f"{LAST_NAMES[int(rng.integers(len(LAST_NAMES)))]}@example.com")
    if kind == "phone":
        number = str(int(rng.integers(6, 10))) + digits(9)
        return [number, f"+91 {number[:5]} {number[5:]}", f"+91-{number}"][i % 3]
    if kind == "aadhaar":
        body = str(int(rng.integers(2, 10))) + digits(10)
        number = body + verhoeff_check_digit(body)
        return number if i % 2 == 0 else " ".join([number[:4], number[4:8], number[8:]])
    if kind == "pan":
        return letters(3) + "P" + letters(1) + digits(4) + letters(1)
    if kind == "card":
        number = make_luhn_number(rng, "4")
        return number if i % 2 == 0 else " ".join(number[j:j + 4] for j in range(0, 16, 4))
    raise ValueError(kind)


def make_decoy_value(rng, kind, i):
    def digits(count):
        return "".join(str(d) for d in rng.integers(0, 10, count))

    if kind == "aadhaar_invalid":
        while True:                                   # redraw if it accidentally passes
            number = str(int(rng.integers(2, 10))) + digits(11)
            if not verhoeff_valid(number):
                return number if i % 2 == 0 else " ".join([number[:4], number[4:8], number[8:]])
    if kind == "card_invalid":
        while True:
            number = "4" + digits(15)
            if not luhn_valid(number):
                return number if i % 2 == 0 else " ".join(number[j:j + 4] for j in range(0, 16, 4))
    if kind == "ten_digit_id":
        return str(int(rng.integers(1, 6))) + digits(9)      # first digit 1-5: not a phone number
    if kind == "obfuscated_email":
        name = FIRST_NAMES[int(rng.integers(len(FIRST_NAMES)))]
        return f"{name} at example dot com" if i % 2 == 0 else f"{name} [at] example.com"
    if kind == "product_code":
        return "".join(chr(ord("A") + int(x)) for x in rng.integers(0, 26, 5)) + digits(5)
    raise ValueError(kind)


PII_SENTENCES = {
    "email": "Contact: {}", "phone": "Please call the customer on {}.",
    "aadhaar": "Aadhaar number shared: {}.", "pan": "PAN on file: {}.",
    "card": "Card used for payment: {}.",
    "aadhaar_invalid": "Internal tracking number: {}.", "card_invalid": "Batch serial: {}.",
    "ten_digit_id": "Linked to order {}.", "obfuscated_email": "Write to {}.",
    "product_code": "Product code {}.",
}


def plant_issues(rng, cfg, records, as_of, dim):
    """Modify disjoint base records and append duplicate copies.

    Returns a list of issues that refer to records by list position (ids are assigned later).
    """
    # One shuffled list, consumed in slices: no base record can receive two issues.
    order = iter(rng.permutation(len(records)).tolist())

    def take(count):
        return [next(order) for _ in range(count)]

    issues, counts = [], {}

    def note(index, issue_type, subtype, difficulty, checks, partner=None, **details):
        issues.append({"index": index, "partner": partner, "issue_type": issue_type, "subtype": subtype,
                       "difficulty": difficulty, "expected_checks": list(checks), "details": details})

    def add_copy(source, text, embedding):
        created, updated = draw_timestamps(rng, cfg, as_of, 0, cfg["normal_max_age_days"])
        original = records[source]
        records.append({"collection": original["collection"], "text": text, "embedding": list(embedding),
                        "metadata": dict(original["metadata"]), "created_at": created, "updated_at": updated})
        return len(records) - 1

    # Rows 1-2: exact duplicates
    dup_checks = ["exact_duplicates", "near_duplicates"]
    for source in take(cfg["dup_identical"]):
        copy = add_copy(source, records[source]["text"], records[source]["embedding"])
        note(copy, "exact_duplicate", "identical", "obvious", dup_checks, partner=source)
    for source in take(cfg["dup_variant"]):
        copy = add_copy(source, case_space_variant(rng, records[source]["text"]), records[source]["embedding"])
        note(copy, "exact_duplicate", "case_whitespace_variant", "subtle", dup_checks, partner=source)
    counts["exact_dup_identical_pairs"] = cfg["dup_identical"]
    counts["exact_dup_variant_pairs"] = cfg["dup_variant"]
    counts["exact_duplicate_pairs"] = cfg["dup_identical"] + cfg["dup_variant"]

    # Rows 3-5: near duplicates and the 0.96 decoy
    for label, target, count, difficulty in cfg["near_dups"]:
        for source in take(count):
            direction = near_duplicate_direction(rng, records[source]["_direction"], target)
            copy = add_copy(source, change_one_word(rng, records[source]["text"]),
                            to_embedding(direction, draw_norm(rng, cfg)))
            checks = [] if difficulty == "decoy" else ["near_duplicates"]
            note(copy, "near_duplicate", label, difficulty, checks, partner=source, target_cosine=target)
        counts[label + "_pairs"] = count

    # Rows 6-9: broken vectors
    for i in take(cfg["zero_vector"]):
        records[i]["embedding"] = [0.0] * dim
        note(i, "broken_vector", "zero_vector", "obvious", ["broken_vectors"])
    counts["zero_vector"] = cfg["zero_vector"]
    for offset in (-cfg["wrong_dim_offset"], cfg["wrong_dim_offset"]):
        for i in take(cfg["wrong_dim_each"]):
            records[i]["embedding"] = to_embedding(unit(rng.normal(size=dim + offset)), draw_norm(rng, cfg))
            note(i, "broken_vector", "wrong_dimension", "obvious", ["broken_vectors"], length=dim + offset)
    counts["wrong_dimension"] = 2 * cfg["wrong_dim_each"]
    for subtype, difficulty in (("norm_outlier_obvious", "obvious"), ("norm_outlier_subtle", "subtle")):
        counts[subtype] = 0
        for norm, count in cfg[subtype]:
            for i in take(count):
                records[i]["embedding"] = to_embedding(records[i]["_direction"], norm)
                note(i, "broken_vector", subtype, difficulty, ["broken_vectors"], target_norm=norm)
            counts[subtype] += count

    # Rows 10-14: missing fields
    for i in take(cfg["empty_text"]):
        records[i]["text"] = ""
        note(i, "missing_field", "empty_text", "obvious", ["missing_fields"])
    for i in take(cfg["null_text"]):
        records[i]["text"] = None
        note(i, "missing_field", "null_text", "obvious", ["missing_fields"])
    for i in take(cfg["whitespace_text"]):
        records[i]["text"] = " " * int(rng.integers(3, 9))
        note(i, "missing_field", "whitespace_text", "subtle", ["missing_fields"])
    for i in take(cfg["null_metadata"]):
        records[i]["metadata"] = None
        note(i, "missing_field", "null_metadata", "obvious", ["missing_fields"])
    for i in take(cfg["empty_metadata"]):
        records[i]["metadata"] = {}
        note(i, "missing_field", "empty_metadata", "subtle", ["missing_fields"])
    for key in ("empty_text", "null_text", "whitespace_text", "null_metadata", "empty_metadata"):
        counts[key] = cfg[key]

    # Row 15: stale records
    for i in take(cfg["stale_record"]):
        records[i]["created_at"], records[i]["updated_at"] = draw_timestamps(
            rng, cfg, as_of, *cfg["stale_age_days"])
        note(i, "stale_record", "stale_record", "obvious", ["stale_records"])
    counts["stale_record"] = cfg["stale_record"]

    # Section 6.1: true PII, then decoys
    for kind, count in cfg["pii"].items():
        for n, i in enumerate(take(count)):
            value = make_pii_value(rng, kind, n)
            records[i]["text"] += " " + PII_SENTENCES[kind].format(value)
            note(i, "pii", kind, "obvious", ["pii"], value=value)
        counts["pii_" + kind] = count
    for kind, count in cfg["decoys"].items():
        for n, i in enumerate(take(count)):
            value = make_decoy_value(rng, kind, n)
            records[i]["text"] += " " + PII_SENTENCES[kind].format(value)
            note(i, "pii_decoy", kind, "decoy", [], value=value)
        counts["decoy_" + kind] = count
    return issues, counts


# =============================================================================
# Section 8: access log
# =============================================================================
class Sampler:
    """Decides which record ids an event returns."""

    def __init__(self, rng, cfg, records, names, pii_ids, duplicate_ids):
        self.pool, self.weights, self.pii_pool, self.cold = {}, {}, {}, set()
        for name in names:
            ids = [r["record_id"] for r in records if r["collection"] == name]
            # Cold set: never returned. It may not contain PII or duplicate-pair members.
            eligible = [x for x in ids if x not in pii_ids and x not in duplicate_ids]
            n_cold = int(round(cfg["cold_fraction"] * len(ids)))
            cold = set(rng.choice(eligible, size=n_cold, replace=False).tolist())
            self.cold |= cold
            warm = [x for x in ids if x not in cold]
            ranked = [warm[i] for i in rng.permutation(len(warm))]     # random popularity ranking
            weights = 1.0 / np.arange(1, len(ranked) + 1) ** cfg["zipf_exponent"]
            self.pool[name] = ranked
            self.weights[name] = weights / weights.sum()
            self.pii_pool[name] = [x for x in ranked if x in pii_ids]

    def natural(self, rng, collection, k):
        chosen = rng.choice(len(self.pool[collection]), size=k, replace=False, p=self.weights[collection])
        return [self.pool[collection][i] for i in chosen]

    def exposing(self, rng, collection, k, fraction):
        """Exactly round(fraction*k) true-PII ids, the rest non-PII (Zipf), in random order."""
        n_pii = int(round(fraction * k))
        pii = self.pii_pool[collection]
        chosen = [pii[i] for i in rng.choice(len(pii), size=n_pii, replace=False)]
        pii_set = set(pii)
        keep = [i for i, x in enumerate(self.pool[collection]) if x not in pii_set]
        weights = self.weights[collection][keep]
        others = rng.choice(keep, size=k - n_pii, replace=False, p=weights / weights.sum())
        chosen += [self.pool[collection][i] for i in others]
        return [chosen[i] for i in rng.permutation(len(chosen))]


def pick(rng, probabilities, size):
    names = list(probabilities)
    return [names[i] for i in rng.choice(len(names), size=size, p=list(probabilities.values()))]


def draw_seconds(rng, hours, size):
    return rng.integers(hours[0] * 3600, hours[1] * 3600, size=size).tolist()


def window_dates(as_of, days):
    dates = [as_of - timedelta(days=days - 1 - i) for i in range(days)]
    return dates, [d for d in dates if d.weekday() < 5]        # Monday=0 ... Friday=4


def build_log(rng, cfg, spec, sampler, as_of, days):
    dates, weekdays = window_dates(as_of, days)
    role_name = {role: name for role, name, _ in spec["collections"]}
    live = [name for role, name, _ in spec["collections"] if role != "archive"]
    humans = spec["humans"]
    events, cases = [], []

    def add(actor, actor_type, day, second, collection, operation, ids, on_behalf_of=None):
        stamp = datetime.combine(day, datetime.min.time()) + timedelta(seconds=int(second))
        events.append({"timestamp": iso(stamp), "actor": actor, "actor_type": actor_type,
                       "on_behalf_of": on_behalf_of, "collection": collection, "operation": operation,
                       "records_returned": len(ids), "returned_ids": ids})

    # ---- planted dates -------------------------------------------------------
    first_allowed = as_of - timedelta(days=cfg["planted_window_days"] - 1)
    candidates = [d for d in weekdays[:-1] if d >= first_allowed]     # never the final weekday

    def choose(options):
        return options[int(rng.integers(len(options)))]

    planted = {i: choose(candidates) for i in range(1, 8)}           # humans 1..7 by index
    planted[4] = choose([d for d in candidates if d != planted[3]])   # 3 and 4 must differ
    exposure_dates = weekdays[-cfg["exposure_days"]:]

    # ---- human users ---------------------------------------------------------
    for index, actor in enumerate(humans, start=1):
        rate = int(rng.integers(cfg["lambda_range"][0], cfg["lambda_range"][1] + 1))
        top_k = int(choose(cfg["top_k_choices"]))
        allowed = list(live)
        if index == 2:
            # A 40x query must fit inside a collection without repeating ids.
            factor = cfg["records_spike_factor"]
            biggest = max(len(sampler.pool[c]) for c in live)
            if top_k * factor > biggest:
                top_k = max(k for k in cfg["top_k_choices"] if k * factor <= biggest)
            allowed = [c for c in live if len(sampler.pool[c]) >= top_k * factor]
        if index == 5:
            allowed = [c for c in live if c != role_name["product"]]
        if index == 6:
            allowed = [c for c in live if c != role_name["hr"]]
        n_homes = min(int(rng.integers(1, 3)), len(allowed))
        homes = [allowed[i] for i in sorted(rng.choice(len(allowed), size=n_homes, replace=False))]
        start = int(choose(cfg["work_start_hours"]))
        hours = (start, start + cfg["work_hours"])
        if index == 7:
            hours = cfg["off_hours_user_day"]
        active = weekdays[-cfg["thin_history_days"]:] if index == 8 else weekdays

        for day in active:
            special = planted.get(index) == day
            n = max(1, int(rng.poisson(rate)))
            if special and index == 1:
                n = cfg["volume_spike_factor"] * rate
            if special and index in (3, 4):
                n = cfg["volume_subtle_factor"] * rate
            if special and index in (5, 6):
                n = max(n, cfg["new_collection_events"])
            if day == active[0]:
                n = max(n, len(homes))

            operations = pick(rng, cfg["human_ops"], n)
            collections = [homes[int(rng.integers(len(homes)))] for _ in range(n)]
            if day == active[0]:
                collections[:len(homes)] = homes          # first-access rule
            if special and index == 2 and "query" not in operations:
                operations[0] = "query"                   # the spike needs at least one query
            if special and index in (5, 6):
                target = role_name["product" if index == 5 else "hr"]
                for j in rng.choice(n, size=cfg["new_collection_events"], replace=False):
                    collections[j] = target
            seconds = draw_seconds(rng, cfg["off_hours"] if (special and index == 7) else hours, n)

            for second, collection, operation in zip(seconds, collections, operations):
                ids = []
                if operation == "query":
                    k = top_k * (cfg["records_spike_factor"] if special and index == 2 else 1)
                    if index == 9 and day in exposure_dates:
                        ids = sampler.exposing(rng, collection, k, cfg["exposure_fraction"])
                    else:
                        ids = sampler.natural(rng, collection, k)
                elif operation == "fetch":
                    ids = sampler.natural(rng, collection, int(rng.integers(1, 4)))
                add(actor, "user", day, second, collection, operation, ids)

        # ---- describe this actor's planted case ------------------------------
        def case(case_type, difficulty, flag, checks, case_dates, description, **extra):
            cases.append({"actor": actor, "dates": [d.isoformat() for d in case_dates],
                          "case_type": case_type, "difficulty": difficulty, "expected_flag": flag,
                          "expected_checks": checks, "description": description,
                          "lambda": rate, "top_k": top_k, "home_collections": homes, **extra})

        deviation = ["actor_deviation"]
        if index == 1:
            case("volume_spike", "obvious", True, deviation, [planted[1]], "100x normal event count")
        elif index == 2:
            case("records_returned_spike", "obvious", True, deviation, [planted[2]],
                 "queries return 40x top_k ids")
        elif index in (3, 4):
            case("volume_3x", "subtle", True, deviation, [planted[index]], "3x normal event count")
        elif index in (5, 6):
            case("first_ever_collection", "subtle", True, deviation, [planted[index]],
                 "first access to a new collection", target_collection=role_name["product" if index == 5 else "hr"])
        elif index == 7:
            case("off_hours", "subtle", True, deviation, [planted[7]], "all events 01:00-03:00 UTC")
        elif index == 8:
            case("thin_history", "decoy", False, [], active,
                 "only 3 active days; low-confidence flag tolerated, high-confidence flag is wrong")
        elif index == 9:
            case("sensitive_exposure", "subtle", True, ["sensitive_exposure"], exposure_dates,
                 "60% of queried ids are true-PII records")

    # ---- service accounts ----------------------------------------------------
    def on_behalf():
        if rng.random() < cfg["on_behalf_prob"]:
            return humans[int(rng.integers(len(humans)))]
        return None

    def service_event(actor, day, second, collection, operation, top_k):
        ids = []
        if operation == "query":
            ids = sampler.natural(rng, collection, top_k)
        elif operation == "fetch":
            ids = sampler.natural(rng, collection, int(rng.integers(1, 4)))
        add(actor, "service", day, second, collection, operation, ids, on_behalf())

    for key in ("search", "chatbot"):
        conf, actor = cfg["services"][key], spec["services"][key]
        colls = [role_name[r] for r in conf["roles"]]
        for day in dates:
            n = max(1, int(rng.poisson(conf["rate"])))
            if day == dates[0]:
                n = max(n, len(colls))
            operations = pick(rng, conf["ops"], n)
            collections = [colls[int(rng.integers(len(colls)))] for _ in range(n)]
            if day == dates[0]:
                collections[:len(colls)] = colls
            for second, collection, operation in zip(draw_seconds(rng, (0, 24), n), collections, operations):
                service_event(actor, day, second, collection, operation, conf["top_k"])

    conf, actor = cfg["services"]["indexer"], spec["services"]["indexer"]
    turn = 0                                                   # round-robin position
    for day in dates:
        n = max(1, int(round(rng.normal(conf["mean"], conf["sd"]))))
        for operation in pick(rng, conf["ops"], n):
            hours = conf["upsert_hours"] if operation == "upsert" else (0, 24)
            service_event(actor, day, draw_seconds(rng, hours, 1)[0], live[turn % len(live)],
                          operation, conf["top_k"])
            turn += 1
    cases.append({"actor": actor, "dates": "all", "case_type": "always_high_volume", "difficulty": "decoy",
                  "expected_flag": False, "expected_checks": [],
                  "description": "high volume every day; normal for this account"})

    conf, actor = cfg["services"]["weekly"], spec["services"]["weekly"]
    mondays = [d for d in dates if d.weekday() == 0]
    for day in mondays:
        n = max(len(live), int(round(rng.normal(conf["mean"], conf["sd"]))))
        collections = [live[int(rng.integers(len(live)))] for _ in range(n)]
        if day == mondays[0]:
            collections[:len(live)] = live
        for second, collection in zip(draw_seconds(rng, conf["hours"], n), collections):
            service_event(actor, day, second, collection, "query", conf["top_k"])
    cases.append({"actor": actor, "dates": "all", "case_type": "weekly_seasonal", "difficulty": "decoy",
                  "expected_flag": False, "expected_checks": [],
                  "description": "active only on Mondays, 06:00-07:00 UTC"})

    # Sort by time (stable for ties), then number, so (timestamp, event_id) order holds.
    events.sort(key=lambda e: (e["timestamp"], e["actor"]))
    events = [{"event_id": f"E{i:07d}", **e} for i, e in enumerate(events, start=1)]
    return events, cases


# =============================================================================
# Section 9 and 11: ground truth and answer key
# =============================================================================
def compute_ground_truth(records, events, issues_out, actors, names):
    pii_type = {x["record_id"]: x["subtype"] for x in issues_out if x["issue_type"] == "pii"}
    collection_of = {r["record_id"]: r["collection"] for r in records}
    returned, seen_collections, pairs = set(), set(), {}
    for e in events:                                   # events are already in time order
        seen_collections.add(e["collection"])
        for record_id in e["returned_ids"]:
            returned.add(record_id)
            if record_id in pii_type:
                key = (e["actor"], record_id)
                if key not in pairs:
                    pairs[key] = {"actor": e["actor"], "record_id": record_id,
                                  "collection": collection_of[record_id], "pii_type": pii_type[record_id],
                                  "times_returned": 0, "first_seen": e["timestamp"]}
                pairs[key]["times_returned"] += 1
    exposure = {actor: 0 for actor in actors}
    for actor, _ in pairs:
        exposure[actor] += 1
    return {"unused_records": [r["record_id"] for r in records if r["record_id"] not in returned],
            "unused_collections": [n for n in names if n not in seen_collections],
            "sensitive_exposure_pairs": [pairs[k] for k in sorted(pairs)],
            "exposure_count_by_actor": exposure}


def generate(cfg, seed, variant, n_records, dim, days, as_of):
    """Steps 1-7 of section 10. Returns records, events and the answer key."""
    spec = cfg["variants"][variant]
    names = [name for _, name, _ in spec["collections"]]
    # One seeded generator; children are spawned in a fixed order so that, for example,
    # changing the log code does not change the records.
    centre_rng, record_rng, plant_rng, sample_rng, log_rng = np.random.default_rng(seed).spawn(5)

    templates = parse_templates()
    centres = make_centres(centre_rng, cfg, spec, dim)
    records = make_base_records(record_rng, cfg, spec, templates, centres, n_records, as_of)
    issues, counts = plant_issues(plant_rng, cfg, records, as_of, dim)
    records = [{"record_id": f"R{i:06d}", **{k: v for k, v in r.items() if not k.startswith("_")}}
               for i, r in enumerate(records, start=1)]

    issues_out = []
    for x in issues:
        record = records[x["index"]]
        issues_out.append({
            "record_id": record["record_id"], "collection": record["collection"],
            "issue_type": x["issue_type"], "subtype": x["subtype"], "difficulty": x["difficulty"],
            "expected_checks": x["expected_checks"],
            "partner_record_id": None if x["partner"] is None else records[x["partner"]]["record_id"],
            "details": x["details"]})
    issues_out.sort(key=lambda x: x["record_id"])

    pii_ids = {x["record_id"] for x in issues_out if x["issue_type"] == "pii"}
    duplicate_ids = {i for x in issues_out if x["partner_record_id"]
                     for i in (x["record_id"], x["partner_record_id"])}
    live = [name for role, name, _ in spec["collections"] if role != "archive"]
    sampler = Sampler(sample_rng, cfg, records, live, pii_ids, duplicate_ids)
    events, cases = build_log(log_rng, cfg, spec, sampler, as_of, days)

    actors = spec["humans"] + list(spec["services"].values())
    case_actors = {c["actor"] for c in cases}
    dates, _ = window_dates(as_of, days)
    key = {
        "meta": {"seed": seed, "variant": variant, "as_of": as_of.isoformat(), "dim": dim,
                 "n_base_records": n_records, "n_total_records": len(records), "n_events": len(events),
                 "window_start": dates[0].isoformat(), "window_end": dates[-1].isoformat(),
                 "generator_version": "1.0",
                 # alt log files have no returned_ids, so these truths cannot be derived from them
                 "record_level_exposure_and_unused_computable_from_files": variant == "standard"},
        "counts": counts,
        "record_issues": issues_out,
        "behavior_cases": cases,
        "normal_actors": [a for a in actors if a not in case_actors],
        "n_actor_days_total": len({(e["actor"], e["timestamp"][:10]) for e in events}),
        **compute_ground_truth(records, events, issues_out, actors, names),
    }
    return records, events, key, sampler.cold


# =============================================================================
# Section 3 and 4: writing files (rendered to bytes first, so they can be compared)
# =============================================================================
RECORD_COLUMNS = ["record_id", "collection", "text", "embedding", "expected_dimension",
                  "metadata", "created_at", "updated_at"]
LOG_COLUMNS = ["event_id", "timestamp", "actor", "actor_type", "on_behalf_of", "collection",
               "operation", "records_returned", "returned_ids"]
ALT_RECORD_NAMES = {"record_id": "doc_id", "collection": "index_name", "text": "content",
                    "embedding": "vector", "expected_dimension": "vector_size",
                    "metadata": "meta", "created_at": "created",
                    "updated_at": "modified"}
ALT_LOG_NAMES = {"timestamp": "ts", "actor": "principal", "collection": "index_name",
                 "operation": "action", "records_returned": "n_results"}
ALT_DROPPED = ["event_id", "actor_type", "on_behalf_of", "returned_ids"]


def render_table(rows, columns, names, fmt):
    header = [names.get(c, c) for c in columns]
    if fmt == "jsonl":
        lines = [json.dumps({h: row[c] for h, c in zip(header, columns)}) for row in rows]
        return ("\n".join(lines) + "\n").encode("utf-8")
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")       # same line ending on every OS
        writer.writerow(header)
        for row in rows:
            writer.writerow([json.dumps(row[c]) if c in ("embedding", "metadata", "returned_ids")
                             else row[c] for c in columns])
        return buffer.getvalue().encode("utf-8")
    import pyarrow as pa
    import pyarrow.parquet as pq
    data = {}
    for h, c in zip(header, columns):
        # Parquet structs cannot tell {} from a struct of nulls, so metadata is a JSON string.
        values = [json.dumps(r[c]) if c == "metadata" else r[c] for r in rows]
        kind = {"embedding": pa.list_(pa.float64()), "returned_ids": pa.list_(pa.string()),
                "records_returned": pa.int64()}.get(c, pa.string())
        data[h] = pa.array(values, type=kind)
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table(data), sink)
    return sink.getvalue().to_pybytes()


def render_files(records, events, key, variant, fmt):
    record_names, log_names, log_columns = {}, {}, LOG_COLUMNS
    if variant == "alt":
        record_names, log_names = ALT_RECORD_NAMES, ALT_LOG_NAMES
        log_columns = [c for c in LOG_COLUMNS if c not in ALT_DROPPED]
    render_records = [{**row, "expected_dimension": key["meta"]["dim"]} for row in records]
    files = {f"records.{fmt}": render_table(render_records, RECORD_COLUMNS, record_names, fmt),
             f"access_log.{fmt}": render_table(events, log_columns, log_names, fmt),
             "answer_key.json": (json.dumps(key, indent=1) + "\n").encode("utf-8")}
    if variant == "alt":
        lines = ["records:"] + [f"  {old}: {new}" for old, new in ALT_RECORD_NAMES.items()]
        lines += ["events:"] + [f"  {old}: {new}" for old, new in ALT_LOG_NAMES.items()]
        files["mapping_alt.yaml"] = ("\n".join(lines) + "\n").encode("utf-8")
    return files


# =============================================================================
# Section 12: self-checks
# =============================================================================
def helper_tests():
    """Return [(name, passed)]."""
    rng = np.random.default_rng(0)
    results = [
        ("luhn accepts 4111111111111111", luhn_valid("4111111111111111")),
        ("luhn rejects 4111111111111112", not luhn_valid("4111111111111112")),
        ("verhoeff accepts 2363", verhoeff_valid("2363")),
        ("verhoeff rejects 2364", not verhoeff_valid("2364")),
        ("verhoeff check digit of 236 is 3", verhoeff_check_digit("236") == "3"),
        ("normalise_text", normalise_text("  Hello   WORLD ") == "hello world"),
    ]
    # Verhoeff must catch EVERY single-digit error and adjacent swap; a mistyped table would not.
    caught = True
    for _ in range(200):
        body = "".join(str(d) for d in rng.integers(0, 10, 11))
        number = body + verhoeff_check_digit(body)
        wrong = [number[:i] + d + number[i + 1:] for i in range(12) for d in "0123456789" if d != number[i]]
        wrong += [number[:i] + number[i + 1] + number[i] + number[i + 2:]
                  for i in range(11) if number[i] != number[i + 1]]
        caught = caught and verhoeff_valid(number) and not any(verhoeff_valid(w) for w in wrong)
    results.append(("verhoeff catches all single-digit errors and adjacent swaps", caught))
    exact = True
    for target in (0.995, 0.985, 0.96):
        u = unit(rng.normal(size=64))
        exact = exact and abs(cosine(u, near_duplicate_direction(rng, u, target)) - target) < 1e-9
    results.append(("near-duplicate constructor hits target within 1e-9", exact))
    return results


def run_checks(cfg, spec, records, events, key, cold, dim, days, as_of):
    """Checks 2-12. Returns [(name, passed)]."""
    results = []
    by_id = {r["record_id"]: r for r in records}
    issues = key["record_issues"]
    pairs = [x for x in issues if x["partner_record_id"]]
    planted_ids = {x["record_id"]: x for x in issues}

    def subtype(name):
        return [x for x in issues if x["subtype"] == name]

    # 2. unique normalised text
    owners = {}
    for r in records:
        norm = normalise_text(r["text"] or "")
        if norm:
            owners.setdefault(norm, []).append(r["record_id"])
    shared = sorted(tuple(sorted(v)) for v in owners.values() if len(v) > 1)
    expected = sorted(tuple(sorted((x["record_id"], x["partner_record_id"])))
                      for x in pairs if x["issue_type"] == "exact_duplicate")
    results.append(("2 normalised text unique except exact-duplicate pairs", shared == expected))

    # 3. pair cosines on the rounded vectors
    ok = True
    for x in pairs:
        a, b = by_id[x["record_id"]], by_id[x["partner_record_id"]]
        value = cosine(a["embedding"], b["embedding"])
        if x["issue_type"] == "exact_duplicate":
            ok = ok and value >= 0.99999 and normalise_text(a["text"]) == normalise_text(b["text"])
        else:
            ok = ok and abs(value - x["details"]["target_cosine"]) <= 0.001 \
                and normalise_text(a["text"]) != normalise_text(b["text"])
    results.append(("3 planted pair cosines on target", ok))

    # 4. no accidental near-duplicates (in blocks, to keep memory small)
    valid = [r for r in records if len(r["embedding"]) == dim and any(r["embedding"])]
    ids = [r["record_id"] for r in valid]
    matrix = np.array([r["embedding"] for r in valid])
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    planted_pairs = {frozenset((x["record_id"], x["partner_record_id"])) for x in pairs}
    accidental = 0
    for start in range(0, len(ids), 500):
        sims = matrix[start:start + 500] @ matrix.T
        for i, j in zip(*np.where(sims >= cfg["natural_cos_limit"])):
            if start + i < j and frozenset((ids[start + i], ids[j])) not in planted_pairs:
                accidental += 1
    results.append(("4 no unplanted pair at cosine >= 0.95", accidental == 0))

    # 5. broken vectors
    zero = [r for r in records if not any(r["embedding"])]
    short = [r for r in records if len(r["embedding"]) == dim - cfg["wrong_dim_offset"]]
    long = [r for r in records if len(r["embedding"]) == dim + cfg["wrong_dim_offset"]]
    odd = [r for r in records if len(r["embedding"]) != dim]
    outliers = subtype("norm_outlier_obvious") + subtype("norm_outlier_subtle")
    ok = (len(zero) == cfg["zero_vector"] and len(short) == len(long) == cfg["wrong_dim_each"]
          and len(odd) == 2 * cfg["wrong_dim_each"]
          and all(abs(np.linalg.norm(by_id[x["record_id"]]["embedding"]) - x["details"]["target_norm"]) <= 0.001
                  for x in outliers))
    results.append(("5 zero, wrong-dimension and norm-outlier vectors", ok))

    # 6. normal norms (everything that is not a planted broken vector)
    normal = [r for r in records if planted_ids.get(r["record_id"], {}).get("issue_type") != "broken_vector"]
    results.append(("6 normal norms within [0.90, 1.10]",
                    all(cfg["norm_min"] - 1e-5 <= np.linalg.norm(r["embedding"]) <= cfg["norm_max"] + 1e-5
                        for r in normal)))

    # 7. counts: key against CONFIG, and the data itself for missing fields
    wanted = {"empty_text": cfg["empty_text"], "null_text": cfg["null_text"],
              "whitespace_text": cfg["whitespace_text"], "null_metadata": cfg["null_metadata"],
              "empty_metadata": cfg["empty_metadata"], "zero_vector": cfg["zero_vector"],
              "wrong_dimension": 2 * cfg["wrong_dim_each"], "stale_record": cfg["stale_record"],
              "identical": cfg["dup_identical"], "case_whitespace_variant": cfg["dup_variant"]}
    wanted.update({label: count for label, _, count, _ in cfg["near_dups"]})
    wanted.update({k: sum(c for _, c in cfg[k]) for k in ("norm_outlier_obvious", "norm_outlier_subtle")})
    wanted.update(cfg["pii"])
    wanted.update(cfg["decoys"])
    texts, metas = [r["text"] for r in records], [r["metadata"] for r in records]
    found = {"empty_text": sum(t == "" for t in texts), "null_text": sum(t is None for t in texts),
             "whitespace_text": sum(bool(t) and not t.strip() for t in texts),
             "null_metadata": sum(m is None for m in metas), "empty_metadata": sum(m == {} for m in metas)}
    ok = (all(len(subtype(k)) == v for k, v in wanted.items())
          and all(found[k] == cfg[k] for k in found) and len(issues) == sum(wanted.values()))
    results.append(("7 planted counts match the key", ok))

    # 8. PII: true values are detected as their type only; nothing else is detected
    ok = True
    for r in records:
        x = planted_ids.get(r["record_id"])
        if x and x["issue_type"] == "pii":
            ok = ok and detect_pii(r["text"]) == [x["subtype"]] and x["details"]["value"] in r["text"]
        else:
            ok = ok and detect_pii(r["text"]) == []
    results.append(("8 PII valid, decoys rejected, no accidental PII", ok))

    # 9. stale
    old = sorted(r["record_id"] for r in records
                 if (as_of - date.fromisoformat(r["updated_at"][:10])).days > cfg["stale_threshold_days"])
    results.append(("9 exactly the planted records are stale",
                    len(old) == cfg["stale_record"] and old == sorted(x["record_id"] for x in subtype("stale_record"))))

    # 10. timestamps (ISO strings in one format sort like times)
    results.append(("10 created_at <= updated_at", all(r["created_at"] <= r["updated_at"] for r in records)))

    # 11. log integrity
    archive = [name for role, name, _ in spec["collections"] if role == "archive"][0]
    ok = True
    for e in events:
        ok = ok and len(e["returned_ids"]) == e["records_returned"] and e["collection"] != archive
        ok = ok and len(set(e["returned_ids"])) == len(e["returned_ids"])
        ok = ok and all(i in by_id and by_id[i]["collection"] == e["collection"] and i not in cold
                        for i in e["returned_ids"])
    results.append(("11 log integrity (ids, lengths, archive, cold set)", ok))

    results += behaviour_checks(cfg, spec, events, key, days, as_of)
    return results


def behaviour_checks(cfg, spec, events, key, days, as_of):
    """Check 12: confirm each case from the log itself."""
    dates, weekdays = window_dates(as_of, days)
    log = {}                                             # actor -> day -> events
    for e in events:
        log.setdefault(e["actor"], {}).setdefault(date.fromisoformat(e["timestamp"][:10]), []).append(e)

    def hours_ok(rows, low, high):
        return all(low <= int(e["timestamp"][11:13]) < high for e in rows)

    results = []
    pii = {x["record_id"] for x in key["record_issues"] if x["issue_type"] == "pii"}
    for c in key["behavior_cases"]:
        actor, kind = c["actor"], c["case_type"]
        mine = log[actor]
        days_listed = [] if c["dates"] == "all" else [date.fromisoformat(d) for d in c["dates"]]
        day = days_listed[0] if days_listed else None
        if kind == "volume_spike":
            ok = len(mine[day]) >= 90 * c["lambda"]
        elif kind == "records_returned_spike":
            queries = [e for e in mine[day] if e["operation"] == "query"]
            ok = bool(queries) and all(e["records_returned"] == cfg["records_spike_factor"] * c["top_k"]
                                       for e in queries)
        elif kind == "volume_3x":
            ok = len(mine[day]) == cfg["volume_subtle_factor"] * c["lambda"]
        elif kind == "first_ever_collection":
            hits = {d: sum(e["collection"] == c["target_collection"] for e in rows) for d, rows in mine.items()}
            ok = hits[day] == cfg["new_collection_events"] and sum(hits.values()) == hits[day]
        elif kind == "off_hours":
            ok = hours_ok(mine[day], *cfg["off_hours"]) and all(
                hours_ok(rows, *cfg["off_hours_user_day"]) for d, rows in mine.items() if d != day)
        elif kind == "thin_history":
            ok = sorted(mine) == weekdays[-cfg["thin_history_days"]:]
        elif kind == "sensitive_exposure":
            ok = True
            for d in days_listed:
                returned = [i for e in mine[d] if e["operation"] == "query" for i in e["returned_ids"]]
                if returned:                       # a day with no query has nothing to measure
                    ok = ok and abs(sum(i in pii for i in returned) / len(returned)
                                    - cfg["exposure_fraction"]) < 1e-9
            ok = ok and any(e["operation"] == "query" for d in days_listed for e in mine[d])
        elif kind == "always_high_volume":
            ok = sorted(mine) == dates and all(len(rows) > 400 for rows in mine.values())
        else:                                      # weekly_seasonal
            ok = sorted(mine) == [d for d in dates if d.weekday() == 0] and all(
                hours_ok(rows, *cfg["services"]["weekly"]["hours"]) for rows in mine.values())
        results.append((f"12 {actor} {kind}", ok))

    # Nobody except user_05/06 may touch a collection for the first time after day one.
    new_allowed = {c["actor"]: c["target_collection"] for c in key["behavior_cases"]
                   if c["case_type"] == "first_ever_collection"}
    ok = True
    for actor, mine in log.items():
        first_day = min(mine)
        first = {e["collection"] for e in mine[first_day]}
        for d, rows in mine.items():
            ok = ok and all(e["collection"] in first or e["collection"] == new_allowed.get(actor) for e in rows)
    results.append(("12 no unplanned first-time collection access", ok))
    humans_weekdays = all(d.weekday() < 5 for a in spec["humans"] for d in log[a])
    results.append(("12 human users active on weekdays only", humans_weekdays))
    return results


# =============================================================================
# Command line
# =============================================================================
def parse_args(cfg, argv=None):
    p = argparse.ArgumentParser(description="Generate synthetic vector-database data with an answer key.")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", help="output directory (default: data/<variant>_seed<seed>)")
    p.add_argument("--variant", choices=["standard", "alt"], default="standard")
    p.add_argument("--n-records", type=int)
    p.add_argument("--dim", type=int)
    p.add_argument("--days", type=int, default=cfg["days"])
    p.add_argument("--as-of", type=date.fromisoformat, default=date.fromisoformat(cfg["as_of"]))
    p.add_argument("--format", choices=["jsonl", "csv", "parquet"], default="jsonl")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)
    spec = cfg["variants"][args.variant]
    args.n_records = spec["n_records"] if args.n_records is None else args.n_records
    args.dim = spec["dim"] if args.dim is None else args.dim
    args.out = args.out or f"data/{args.variant}_seed{args.seed}"
    if not cfg["min_records"] <= args.n_records <= cfg["max_records"]:
        p.error(f"--n-records must be between {cfg['min_records']} and {cfg['max_records']}")
    if args.dim < cfg["min_dim"]:
        p.error(f"--dim must be at least {cfg['min_dim']}")
    if args.days < cfg["min_days"]:
        p.error(f"--days must be at least {cfg['min_days']}")
    return args


def print_results(results):
    for name, passed in results:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")


def main(argv=None):
    cfg = CONFIG
    args = parse_args(cfg, argv)
    if args.self_test:
        results = helper_tests()
        print_results(results)
        return 0 if all(ok for _, ok in results) else 1
    if args.format == "parquet":
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            raise SystemExit("--format parquet needs pyarrow (pip install pyarrow). Use jsonl or csv instead.")

    def build():
        records, events, key, cold = generate(cfg, args.seed, args.variant, args.n_records,
                                              args.dim, args.days, args.as_of)
        return records, events, key, cold, render_files(records, events, key, args.variant, args.format)

    records, events, key, cold, files = build()
    spec = cfg["variants"][args.variant]
    results = [("1 same seed gives identical bytes", files == build()[4])]     # build everything twice
    results += run_checks(cfg, spec, records, events, key, cold, args.dim, args.days, args.as_of)
    results += [("13 " + name, ok) for name, ok in helper_tests()]

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_bytes(content)

    print(f"Output directory: {out}")
    print(f"Total records:    {len(records)}  ({args.n_records} base + {len(records) - args.n_records} copies)")
    print(f"Total events:     {len(events)}")
    print(f"Actors:           {len(spec['humans']) + len(spec['services'])}")
    print("Planted items:")
    for name, count in key["counts"].items():
        print(f"  {name:28s}{count}")
    print("Self-checks:")
    print_results(results)
    failed = sum(not ok for _, ok in results)
    print(f"{len(results) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Generate sample knowledge PDFs and knowledge_base/manifest.csv for development.

The documents are fictional and match the development customers, sites and roles
in app/core/development_identities.py, so access rules can be tested end to end.
Replace them with the organisation's PDFs later (see the README).

    python scripts/generate_sample_knowledge.py
"""

import csv
from pathlib import Path

from fpdf import FPDF

ROOT = Path(__file__).resolve().parents[1] / "knowledge_base"
BANNER = "SAMPLE DOCUMENT - FICTIONAL - NOT REAL COMPANY DATA"

# Each document: manifest fields, then pages; each page is a list of
# (heading, paragraphs).
DOCUMENTS: list[dict[str, object]] = [
    {
        "file": "network/sample-network-troubleshooting-runbook.pdf",
        "title": "Network Troubleshooting Runbook - North Site",
        "customer_id": "customer-alpha",
        "site_id": "alpha-north",
        "classification": "internal",
        "owner": "NOC",
        "pages": [
            [
                (
                    "1 Purpose",
                    [
                        "This runbook explains how the NOC diagnoses latency, packet loss "
                        "and link failures at the alpha-north site. Follow the steps in "
                        "order and record every action in the incident ticket.",
                    ],
                ),
                (
                    "2 Symptoms and thresholds",
                    [
                        "Treat latency as degraded when round-trip time to the core "
                        "gateway exceeds 80 ms for five minutes, and as critical above "
                        "150 ms. Packet loss above 2 percent on uplink UPL-N1 is critical.",
                        "Users usually report slow file shares, dropped video calls or "
                        "timeouts in the ERP client before monitoring alerts fire.",
                    ],
                ),
            ],
            [
                (
                    "3 Diagnosis",
                    [
                        "3.1 Check the uplink. Run a continuous ping to 10.20.0.1 and "
                        "check interface counters on switch NSW-CORE-01. CRC errors that "
                        "increase every minute point to a faulty SFP or patch lead.",
                        "3.2 Check the error code. Alarm LNK-DOWN-17 means the primary "
                        "fibre uplink is down and traffic has failed over to the LTE "
                        "backup, which explains latency above 150 ms.",
                        "3.3 Check for saturation. If uplink utilisation is above 90 "
                        "percent, identify the top talkers with NetFlow before changing "
                        "any QoS policy.",
                    ],
                ),
                (
                    "4 Escalation",
                    [
                        "Escalate to the NOC team lead after 30 minutes without a "
                        "confirmed cause, or immediately for LNK-DOWN-17. Carrier faults "
                        "are raised with the ISP using circuit reference CKT-4471.",
                    ],
                ),
            ],
        ],
    },
    {
        "file": "infrastructure/sample-vpn-access-procedure.pdf",
        "title": "VPN Access Procedure - West Site",
        "customer_id": "customer-alpha",
        "site_id": "alpha-west",
        "classification": "internal",
        "owner": "Support",
        "pages": [
            [
                (
                    "1 Scope",
                    [
                        "This procedure covers remote access to the alpha-west site "
                        "through the SecureTunnel VPN gateway. It applies to employees "
                        "and approved contractors.",
                    ],
                ),
                (
                    "2 Requesting access",
                    [
                        "Access is requested through a service ticket in the Access "
                        "category. The requester's manager must approve the request and "
                        "the device must pass the compliance check before an account is "
                        "enabled.",
                        "Device compliance requires disk encryption, a supported "
                        "operating system, current antivirus signatures and enrolment "
                        "in device management.",
                    ],
                ),
            ],
            [
                (
                    "3 Common errors",
                    [
                        "Error VPN-809 means the client cannot reach the gateway; check "
                        "that UDP port 4500 is not blocked by the home router or hotel "
                        "network.",
                        "Error VPN-691 means authentication failed. Confirm the user "
                        "completed multi-factor authentication and that the account is "
                        "not locked.",
                    ],
                ),
                (
                    "4 Revoking access",
                    [
                        "Support revokes VPN access on the last working day of a leaver "
                        "or immediately when a device is reported lost or stolen.",
                    ],
                ),
            ],
        ],
    },
    {
        "file": "soc/sample-siem-alert-triage-playbook.pdf",
        "title": "SIEM Alert Triage Playbook",
        "customer_id": "customer-bravo",
        "site_id": "bravo-central",
        "classification": "restricted",
        "owner": "SOC",
        "pages": [
            [
                (
                    "1 Purpose",
                    [
                        "This playbook guides SOC analysts through the first 30 minutes "
                        "of a SIEM alert for the bravo-central environment.",
                    ],
                ),
                (
                    "2 Alert severities",
                    [
                        "Critical alerts are acknowledged within 10 minutes, high within "
                        "30 minutes and medium within 4 hours. Low alerts are reviewed "
                        "in the daily triage meeting.",
                    ],
                ),
            ],
            [
                (
                    "3 Brute-force authentication",
                    [
                        "Rule AUTH-BRUTE-01 fires after 20 failed sign-ins for one "
                        "account within 5 minutes. Check the source IP reputation, "
                        "whether any attempt succeeded, and whether the account is "
                        "privileged.",
                        "If a sign-in succeeded after the failures, disable the account, "
                        "revoke active sessions and escalate to the SOC team lead as a "
                        "suspected compromise.",
                    ],
                ),
                (
                    "4 Impossible travel",
                    [
                        "Rule GEO-TRAVEL-02 fires when one account signs in from two "
                        "countries within an interval too short to travel. Confirm with "
                        "the user through a known contact channel before closing it as "
                        "a VPN or proxy artefact.",
                    ],
                ),
            ],
        ],
    },
    {
        "file": "network/sample-wireless-site-survey-guide.pdf",
        "title": "Wireless Site Survey Guide",
        "customer_id": "customer-alpha",
        "site_id": "*",
        "classification": "internal",
        "owner": "Facilities",
        "pages": [
            [
                (
                    "1 Coverage targets",
                    [
                        "Office areas need a signal of at least -67 dBm on 5 GHz for "
                        "voice and video, with a signal-to-noise ratio above 25 dB. "
                        "Warehouses may use -72 dBm where only scanners are used.",
                    ],
                ),
                (
                    "2 Channel planning",
                    [
                        "Use non-overlapping 20 MHz channels in dense areas and avoid "
                        "DFS channels near the loading bays, where radar events have "
                        "caused access points to change channel.",
                    ],
                ),
            ],
            [
                (
                    "3 Survey steps",
                    [
                        "Walk every room with the survey laptop, record the heat map, "
                        "and mark dead zones. Repeat after furniture moves or new "
                        "partitions are installed.",
                    ],
                ),
            ],
        ],
    },
    {
        "file": "firewall/sample-firewall-change-procedure.pdf",
        "title": "Firewall Change Procedure",
        "customer_id": "customer-alpha",
        "site_id": "*",
        "classification": "restricted",
        "owner": "NOC",
        "pages": [
            [
                (
                    "1 Approval",
                    [
                        "Every firewall rule change needs an approved change request and "
                        "Change Advisory Board (CAB) sign-off, except emergency changes "
                        "approved by the NOC team lead.",
                    ],
                ),
                (
                    "2 Change window",
                    [
                        "Standard changes are made on Tuesdays and Thursdays between "
                        "22:00 and 23:30. A peer must review the rule before it is "
                        "committed on firewall FW-EDGE-01.",
                    ],
                ),
            ],
            [
                (
                    "3 Rollback",
                    [
                        "Save the running configuration before the change. If "
                        "monitoring shows failures within 15 minutes, restore the saved "
                        "configuration and record the rollback in the change request.",
                    ],
                ),
            ],
        ],
    },
    {
        "file": "company/sample-it-acceptable-use-policy.pdf",
        "title": "IT Acceptable Use Policy",
        "customer_id": "*",
        "site_id": "*",
        "classification": "public",
        "owner": "IT",
        "pages": [
            [
                (
                    "1 Passwords",
                    [
                        "Passwords must be at least 14 characters and must not be reused "
                        "across systems. Multi-factor authentication is required for "
                        "email, VPN and administrative access.",
                    ],
                ),
                (
                    "2 Reporting incidents",
                    [
                        "Report lost devices, suspicious emails and suspected security "
                        "incidents to the service desk immediately, even outside working "
                        "hours.",
                    ],
                ),
            ],
            [
                (
                    "3 Acceptable use",
                    [
                        "Company devices and accounts are for business use. Do not "
                        "install unapproved software, disable security tools, or store "
                        "company data on personal cloud storage.",
                    ],
                ),
            ],
        ],
    },
]


class SamplePdf(FPDF):
    def header(self) -> None:
        self.set_font("Helvetica", "B", 8)
        self.set_text_color(160, 0, 0)
        self.cell(0, 6, BANNER, align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.cell(0, 6, f"Page {self.page_no()}", align="C")


def build(document: dict[str, object], path: Path) -> None:
    pdf = SamplePdf()
    pdf.set_auto_page_break(auto=True, margin=15)
    pages = document["pages"]
    assert isinstance(pages, list)
    for index, sections in enumerate(pages):
        pdf.add_page()
        if index == 0:
            pdf.set_font("Helvetica", "B", 16)
            pdf.multi_cell(0, 9, str(document["title"]), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(4)
        for heading, paragraphs in sections:
            pdf.set_font("Helvetica", "B", 12)
            pdf.multi_cell(0, 7, heading, new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", "", 11)
            for paragraph in paragraphs:
                pdf.multi_cell(0, 6, paragraph, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
            pdf.ln(2)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))


def main() -> None:
    columns = ["file", "title", "customer_id", "site_id", "classification", "owner"]
    with (ROOT / "manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for document in DOCUMENTS:
            build(document, ROOT / str(document["file"]))
            writer.writerow({column: document[column] for column in columns})
            print(f"wrote {document['file']}")
    print(f"wrote {ROOT / 'manifest.csv'}")


if __name__ == "__main__":
    main()

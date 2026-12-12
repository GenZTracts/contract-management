"""Hand-written contracts in many styles, each with the answer a reader should give.

Used by tests/test_reader_variety.py. All names, amounts and dates are made up. A field
set to None must stay empty (the contract does not state it, or states it in a way that
should not be guessed); NA means "either answer is acceptable".

To teach the reader a new wording, add a contract here first, watch the test fail, then
change app/contract_reader.py until it passes.
"""

from datetime import date as D
from decimal import Decimal as M

H = "Synthetic Valley Rural Hospital"
NA = "NA"  # not scored
STYLES = [
 ("software license, long form",
  f"SOFTWARE LICENSE AND SUPPORT AGREEMENT This Software License and Support Agreement (the \"Agreement\") is entered into as of the 1st day of July, 2025 (the \"Effective Date\"), by and between Corvane Digital Health, Inc., a Delaware corporation (\"Licensor\"), and {H} (\"Licensee\"). 2. TERM. The initial term of this Agreement shall be thirty-six (36) months commencing on the Effective Date. 3. FEES. Licensee shall pay Licensor an annual license fee of $48,000.00. Total fees over the initial term are $144,000. 4. RENEWAL. Following the initial term, this Agreement will renew for successive twelve (12) month periods unless either party provides written notice of non-renewal at least ninety (90) days before the end of the then-current term.",
  dict(vendor="Corvane Digital Health, Inc.", start=D(2025,7,1), end=D(2028,6,30), value=M(144000), auto=True, notice=90)),
 ("staffing order form",
  f"Staffing Services Order Form Client: {H} Agency: Pellam Nurse Partners LLC Start Date: 03/15/2026 End Date: 09/14/2026 Estimated total cost: $212,500.00 This order does not renew automatically. Either party may cancel on 14 days notice.",
  dict(vendor="Pellam Nurse Partners LLC", start=D(2026,3,15), end=D(2026,9,14), value=M("212500.00"), auto=False, notice=None)),
 ("maintenance quote",
  f"MAINTENANCE AGREEMENT Prepared for {H}. Provider: Tolliver Imaging Service Co. Coverage period: January 1, 2025 through December 31, 2027. Annual maintenance charge: $18,750 payable quarterly. Automatic renewal: Yes. Notice of non-renewal: 60 days.",
  dict(vendor="Tolliver Imaging Service Co.", start=D(2025,1,1), end=D(2027,12,31), value=M("56250.00"), auto=True, notice=60)),
 ("supply agreement",
  f"SUPPLY AGREEMENT This agreement is made on 12 September 2024 between Marlow Surgical Supplies Ltd. (\"Seller\") and {H} (\"Buyer\"). The agreement runs for two years from the date above. The estimated annual purchases are $320,000; the maximum total commitment is $640,000. The agreement renews for one-year periods unless Buyer gives sixty (60) days written notice.",
  dict(vendor="Marlow Surgical Supplies Ltd.", start=D(2024,9,12), end=D(2026,9,11), value=M(640000), auto=True, notice=60)),
 ("consulting letter",
  f"Dear {H} team: This letter confirms that Hargrave Advisory Group will provide consulting services beginning on April 1, 2026 and ending on June 30, 2026. Our fee for the engagement is a fixed $55,000. No renewal is implied.",
  dict(vendor="Hargrave Advisory Group", start=D(2026,4,1), end=D(2026,6,30), value=M(55000), auto=False, notice=None)),
 ("equipment lease, monthly",
  f"EQUIPMENT LEASE AGREEMENT Lessor: Northgate Medical Leasing LLC. Lessee: {H}. Lease commencement: February 1, 2025. Lease term: 48 months. Monthly rent: $2,150.00. At the end of the term the Lessee may purchase the equipment for fair market value.",
  dict(vendor="Northgate Medical Leasing LLC", start=D(2025,2,1), end=D(2029,1,31), value=M(103200), auto=None, notice=None)),
 ("services agreement, defined terms",
  f"This MASTER SERVICES AGREEMENT is dated June 3, 2023 and is between Quillon Laboratory Partners, LP (\"Provider\") and {H} (\"Hospital\"). Term. The term begins on the date of this Agreement and expires on June 2, 2026. Compensation. Hospital will pay Provider the fees in Exhibit A, not to exceed $90,000 in the aggregate. This Agreement may be renewed only by written agreement of the parties.",
  dict(vendor="Quillon Laboratory Partners, LP", start=D(2023,6,3), end=D(2026,6,2), value=M(90000), auto=False, notice=None)),
 ("no dates at all",
  f"CONSULTING AGREEMENT between {H} and Wexcombe Consulting LLC. The consultant will advise on scheduling. Fees will be invoiced monthly.",
  dict(vendor="Wexcombe Consulting LLC", start=None, end=None, value=None, auto=None, notice=None)),
 ("european order, month words",
  f"SOFTWARE LICENSE AGREEMENT Licensor: Brandvik Systems Inc. Licensee: {H}. Effective as of 5 January 2026. Expiration: 4 January 2029. License fee (total for the term): USD 72,000. Renews automatically for additional one (1) year terms unless terminated on at least 30 days' prior written notice.",
  dict(vendor="Brandvik Systems Inc.", start=D(2026,1,5), end=D(2029,1,4), value=M(72000), auto=True, notice=30)),
 ("lease, rent per year",
  f"LEASE AGREEMENT THIS LEASE is made as of March 1, 2022, between Fairmont Properties, LLC (\"Landlord\") and {H} (\"Tenant\"). The term of this Lease is five (5) years commencing March 1, 2022. Base rent is $36,000 per year payable monthly.",
  dict(vendor="Fairmont Properties, LLC", start=D(2022,3,1), end=D(2027,2,28), value=M(180000), auto=None, notice=None)),
 ("amount in words and figures",
  f"MAINTENANCE AGREEMENT Contractor: Pryor Elevator Co. will maintain the elevators at {H} from 1 October 2025 until 30 September 2026 for a price of Twelve Thousand Dollars ($12,000.00). This Agreement shall automatically renew for one year unless either party gives notice at least 45 days before expiry.",
  dict(vendor="Pryor Elevator Co.", start=D(2025,10,1), end=D(2026,9,30), value=M(12000), auto=True, notice=45)),
 ("two vendors named",
  f"SUPPLIES AGREEMENT Hospital: {H}. Primary supplier: Ardmore Pharma Corp. Backup supplier: Zelling Wholesale Inc. Effective Date: August 1, 2025. End Date: July 31, 2026. Total contract value: $410,000.",
  dict(vendor=None, start=D(2025,8,1), end=D(2026,7,31), value=M(410000), auto=None, notice=None)),
 ("cost is monthly only",
  f"STAFFING AGREEMENT Agency: Halvorsen Staffing Co. Hospital: {H}. Term: June 1, 2025 to May 31, 2026. Weekly bill rate: $1,900 per nurse. Automatic renewal: No.",
  dict(vendor="Halvorsen Staffing Co.", start=D(2025,6,1), end=D(2026,5,31), value=None, auto=False, notice=None)),
 ("dated header, numeric slash day-first style ambiguous",
  f"CONSULTING AGREEMENT {H} (the \"Hospital\") engages Linden Compliance Group, LLC (\"Consultant\") effective 11/02/2025. The engagement ends 11/01/2026. The Consultant will be paid $64,800 in total.",
  dict(vendor="Linden Compliance Group, LLC", start=D(2025,11,2), end=D(2026,11,1), value=M(64800), auto=None, notice=None)),
 ("renewal worded as rollover",
  f"EQUIPMENT LEASE Lessor: Rivermark Capital LLC; Lessee: {H}. Effective Date: May 1, 2024. The lease continues month to month after April 30, 2027 until either party terminates on 30 days' notice. Total rent for the initial term: $98,400.",
  dict(vendor="Rivermark Capital LLC", start=D(2024,5,1), end=D(2027,4,30), value=M(98400), auto=None, notice=None)),
 ("service agreement with a table-like header",
  f"AGREEMENT NUMBER 2025-114 PARTIES {H} / Yarrow Biomedical Engineering, Inc. TERM 24 months from January 1, 2026 TOTAL FEES $156,000 AUTO RENEW No",
  dict(vendor="Yarrow Biomedical Engineering, Inc.", start=D(2026,1,1), end=D(2027,12,31), value=M(156000), auto=False, notice=None)),
]
FRESH = [
 ("lab services",
  f"CLINICAL LABORATORY SERVICES AGREEMENT This Agreement is effective January 15, 2025 and is entered into between {H} (\"Hospital\") and Ostrander Diagnostics, LLC (\"Laboratory\"). Term: This Agreement has a term of three years. Pricing: Hospital will pay the fees in Schedule 1, estimated at $275,000 for the term. Renewal: The Agreement automatically renews for one-year terms unless terminated by either party with 90 days notice.",
  dict(vendor="Ostrander Diagnostics, LLC", start=D(2025,1,15), end=D(2028,1,14), value=NA, auto=True, notice=90)),
 ("IT support",
  f"Managed IT Services Agreement. Customer: {H}. Service Provider: Denholm Network Solutions Inc. Commencement: 2025-09-01. Expiration: 2027-08-31. Contract price: $134,400.00. This Agreement does not renew automatically.",
  dict(vendor="Denholm Network Solutions Inc.", start=D(2025,9,1), end=D(2027,8,31), value=M("134400.00"), auto=False, notice=None)),
 ("copier lease",
  f"EQUIPMENT LEASE This lease commences on the 1st of April 2024 between Westbrook Office Equipment Corp. as lessor and {H} as lessee for a period of 36 months at $890 per month.",
  dict(vendor="Westbrook Office Equipment Corp.", start=D(2024,4,1), end=D(2027,3,31), value=M(32040), auto=None, notice=None)),
 ("pharmacy supply",
  f"SUPPLY AGREEMENT between Cobalt Pharmaceutical Distributors, Inc. and {H}, effective as of August 1, 2025, for a term ending July 31, 2027. Purchases will be made at the prices in Exhibit B. Either party may terminate for convenience on 60 days written notice.",
  dict(vendor="Cobalt Pharmaceutical Distributors, Inc.", start=D(2025,8,1), end=D(2027,7,31), value=None, auto=None, notice=NA)),
 ("locum staffing",
  f"STAFFING AGENCY AGREEMENT Between {H} and Meridian Locum Tenens, LLC. Dated: November 3, 2025. Initial Term: twelve (12) months. Fees: Hospital will pay a total not to exceed $480,000. Renewal: Auto-renews for 12-month periods unless either party gives 60 days' notice.",
  dict(vendor="Meridian Locum Tenens, LLC", start=D(2025,11,3), end=D(2026,11,2), value=M(480000), auto=True, notice=60)),
 ("elevator maintenance",
  f"MAINTENANCE AGREEMENT {H} hereby engages Vantor Lift Services, Inc. (\"Contractor\") to maintain its elevators. Agreement Period: July 1, 2025 - June 30, 2028. Annual fee: $21,600.",
  dict(vendor="Vantor Lift Services, Inc.", start=D(2025,7,1), end=D(2028,6,30), value=M(64800), auto=None, notice=None)),
 ("software subscription",
  f"SOFTWARE LICENSE AGREEMENT. Licensor: Quillfeather Analytics Inc. Licensee: {H}. Subscription Start Date: March 1, 2026. Subscription End Date: February 28, 2027. Subscription fee: $39,500 (one-time, paid in advance). Renews automatically for 1 year unless cancelled 30 days before the end date.",
  dict(vendor="Quillfeather Analytics Inc.", start=D(2026,3,1), end=D(2027,2,28), value=NA, auto=True, notice=30)),
 ("consulting SOW",
  f"CONSULTING AGREEMENT STATEMENT OF WORK NO. 3 {H} and Ridgeway Healthcare Advisors, LLC. The work starts on September 8, 2025 and will be completed by December 19, 2025. Fixed fee: $72,500.",
  dict(vendor="Ridgeway Healthcare Advisors, LLC", start=D(2025,9,8), end=D(2025,12,19), value=M(72500), auto=None, notice=None)),
 ("long preamble",
  f"EQUIPMENT LEASE AGREEMENT THIS EQUIPMENT LEASE AGREEMENT (this \"Lease\") is made this 14th day of February, 2025, by and between Lakemont Financial Services, Inc., a Pennsylvania corporation (\"Lessor\"), and {H}, a nonprofit corporation (\"Lessee\"). The Lease term shall be sixty (60) months beginning on the date of this Lease. Lessee shall pay Lessor $3,400 per month.",
  dict(vendor="Lakemont Financial Services, Inc.", start=D(2025,2,14), end=D(2030,2,13), value=M(204000), auto=None, notice=None)),
 ("terse",
  f"SUPPLIES — {H} — Prestwick Medical Supply LLC — 07/01/2025 to 06/30/2026 — $88,000 — renews automatically — 45 days notice",
  dict(vendor="Prestwick Medical Supply LLC", start=D(2025,7,1), end=D(2026,6,30), value=M(88000), auto=True, notice=45)),
 ("amendment style",
  f"FIRST AMENDMENT TO MAINTENANCE AGREEMENT This First Amendment is made as of May 5, 2026 to the Maintenance Agreement dated June 1, 2024 between Hollis Climate Controls Co. and {H}. The term is extended through May 31, 2029.",
  dict(vendor="Hollis Climate Controls Co.", start=NA, end=D(2029,5,31), value=None, auto=None, notice=None)),
 ("plain words dates",
  f"CONSULTING AGREEMENT {H} will pay Elmsworth Strategy Partners LLC a total of $60,000 for work from the first of October 2025 until the thirty-first of March 2026.",
  dict(vendor="Elmsworth Strategy Partners LLC", start=NA, end=NA, value=M(60000), auto=None, notice=None)),
]
TRAPS = [
 ("late fee and insurance",
  f"SUPPLIES AGREEMENT {H} and Garnet Wholesale Co. Effective Date: June 1, 2025. End Date: May 31, 2026. A late fee of $50 applies to payments more than 30 days overdue. Garnet will carry liability insurance of $1,000,000 per occurrence. Purchases are made at Exhibit A prices.",
  dict(vendor="Garnet Wholesale Co.", start=D(2025,6,1), end=D(2026,5,31), value=None, auto=None, notice=None)),
 ("revision history",
  f"CONSULTING AGREEMENT between {H} and Pinecrest Advisory LLC. Revision history: v1 drafted January 4, 2024; v2 reviewed March 9, 2024. The Effective Date is May 2, 2024 and the agreement ends on May 1, 2025. Fixed fee: $30,000.",
  dict(vendor="Pinecrest Advisory LLC", start=D(2024,5,2), end=D(2025,5,1), value=M(30000), auto=None, notice=None)),
 ("deposit and per-diem",
  f"STAFFING AGENCY AGREEMENT {H} / Aldous Nurse Staffing Inc. Effective: April 1, 2025. Expires: March 31, 2026. Deposit: $5,000 refundable. Per diem rate $450 per shift. Total spend is estimated at $190,000.",
  dict(vendor="Aldous Nurse Staffing Inc.", start=D(2025,4,1), end=D(2026,3,31), value=M(190000), auto=None, notice=NA)),
 ("notice not about renewal",
  f"SOFTWARE LICENSE AGREEMENT Licensor: Tamarack Data Inc. Licensee: {H}. Effective Date: January 1, 2025. Expiration Date: December 31, 2025. Licensee must report defects within 10 days. Payment is due within 30 days of invoice. The agreement does not renew automatically. Total fees: $12,000.",
  dict(vendor="Tamarack Data Inc.", start=D(2025,1,1), end=D(2025,12,31), value=M(12000), auto=False, notice=None)),
 ("hospital only",
  f"MAINTENANCE AGREEMENT This agreement is made by {H} for building maintenance. Term: July 1, 2025 through June 30, 2026.",
  dict(vendor=None, start=D(2025,7,1), end=D(2026,6,30), value=None, auto=None, notice=None)),
 ("phone numbers and addresses",
  f"CONSULTING AGREEMENT {H}, 100 Main Street, Suite 400 (555-0142) and Calloway Group LLC, 2200 Oak Avenue, Floor 12. Effective Date: February 3, 2026. The term is one (1) year.",
  dict(vendor="Calloway Group LLC", start=D(2026,2,3), end=D(2027,2,2), value=None, auto=None, notice=None)),
]

# A lease whose start is set by another document, with the day left blank: no dates.
NO_CALENDAR_DATE = [
    (
        "start set by another document",
        "THIS LEASE (\"Lease\"), made and entered into as of the___ day of September, 1997, by and "
        "between Fairmont Properties, Inc., a Delaware corporation (hereinafter called \"Landlord\"), "
        f"and {H}, a nonprofit corporation (hereinafter called \"Tenant\"). Section 3.01. THE ORIGINAL "
        "TERM. The original term of this Lease is for a period of two (2) years. The beginning date of the "
        "Original Term (hereinafter called the \"Commencement Date\") shall be as of the \"Closing Date\" "
        "under the Asset Purchase Agreement. Tenant shall pay an annual rent of $15,300.00.",
        dict(vendor="Fairmont Properties, Inc.", start=None, end=None, value=M("30600.00"), auto=None, notice=NA),
    ),
]

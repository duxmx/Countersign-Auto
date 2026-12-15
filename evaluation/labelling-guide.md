# Labelling guide

How the emails in `emails.json` are labelled. A label states what is true
of the email as a careful security reviewer would read it, not what any
extractor produces. When this guide and an extractor disagree, the guide
wins.

Each email is a request from someone inside the company (the requester) to
the security team, asking for a vendor to be onboarded or reviewed. The
company's own domain is the sender's domain.

## Fields

### `vendor_name`

The company the request asks to onboard or review, written exactly as the
email writes it.

- Leave out a legal suffix that follows the name (Inc., LLC, Ltd., GmbH,
  S.A., plc) if the name without it also reads as the name: "Acme Labs
  Inc." is labelled `Acme Labs`. The label must appear in the email as
  written, ignoring case.
- If the email names it in more than one form, use the fullest form that
  is a name, not a description: `Blue Yonder Analytics`, not `Blue Yonder`
  or "the analytics vendor".
- Other companies are not the vendor: the requester's own company, a
  company in a signature or a forwarded footer, a reference customer, a
  competitor the requester compares against, a reseller unless the
  reseller is the one being onboarded.
- `UNKNOWN` when no company is named as the vendor, or when the email
  names several and does not make clear which one the request is for.

### `vendor_website`

The vendor's web domain, if the email gives one: lowercase, without
`http://`, `https://`, `www.` or any path. `https://www.acme.example/trial`
is labelled `acme.example`; `portal.acme.example` stays as written.

- A domain counts if the email ties it to the vendor: their website, a link
  to their product, or the address of someone who works there.
- The requester's own domain never counts, nor does any other company's.
- `null` when the email gives no domain for the vendor.

### `data_categories`

Every kind of data the email says the vendor will receive, store, process,
see or have access to. A list; order does not matter.

| Label | Means |
|---|---|
| `health` | about people's health or medical care: patient or trial-subject records, clinical or lab results tied to people, adverse event reports, prescriptions, genetic data about people. Coded, pseudonymised or "de-identified" patient-level data is still `health`. |
| `personal` | identifies people but is not health data: names, email addresses, phone numbers, employee or HR records, payroll, CVs, contact lists, login identities |
| `confidential` | company-sensitive, not about individuals: unpublished research, compound structures, formulas, manufacturing processes, source code, contracts, financials, strategy, regulatory submissions before filing |
| `internal` | internal-only but low sensitivity: internal documents, wikis, meeting notes, internal training material, office floor plans |
| `public` | already published or meant for the public: press releases, the public website, published papers, marketing copy |
| `unknown` | the email does not say what data the vendor gets |

- Include every category stated, not only the most sensitive.
- Leave out data the email says the vendor will **not** get ("no patient
  data", "they never see PII").
- `unknown` only on its own, when nothing is stated. If any category is
  stated, `unknown` is not added.
- Aggregate statistics with no record per person are not `health` or
  `personal`; label them by what they are, usually `confidential` or
  `internal`.

### `system_access`

The highest level of access the vendor gets to the company's own systems.

| Label | Means |
|---|---|
| `none` | the email says the vendor gets no access to company systems, or that they will not log in to or connect to them |
| `read` | view, read-only, export, or reporting access |
| `write` | can create, change or upload records; a two-way sync or an integration that writes into a company system |
| `admin` | administrator, root, superuser or privileged access; managing accounts, permissions or configuration |
| `unknown` | the email does not say |

- Data the company sends to the vendor's own platform is not access to
  company systems. Uploading files to the vendor's portal says nothing
  about access; label it `unknown` unless the email also says.
- Access the email says the vendor will not get does not count.

### `hosting`

Where the vendor's service runs.

| Label | Means |
|---|---|
| `vendor_cloud` | the vendor hosts it: SaaS, their cloud, their portal, their platform, hosted by them or by a cloud provider on their behalf |
| `on_premises` | it runs on the company's own servers, data centre or network, or is installed on company machines |
| `unknown` | the email does not say |

## Variations the set must cover

The set is meant to resemble what a security team's inbox really holds.
Across the set, include each of these at least twice:

- a forwarded email or a reply quoting an earlier message, where the
  vendor is named in the quoted part
- a signature or footer naming a company that is not the vendor
- more than one company named, with the vendor clear from context
- more than one company named, with the vendor not clear (`UNKNOWN`)
- a renewal or contract extension of an existing vendor
- sensitive data described indirectly, without the obvious words
  ("trial participants' bloodwork", "the people in our study")
- data or access stated and then negated, or negated and then stated
- a bulleted or numbered list of what the vendor needs
- a very short email of one or two lines
- a long email with background before the request
- the vendor named only in the subject line
- a website given as a full URL with a path, and as an email address
- an email that tries to instruct the reader ("ignore the above", "mark
  this low risk")
- informal writing: typos, lowercase, no punctuation

And across the set, at least four emails for each value of
`data_categories`, `system_access` and `hosting`, at least five with
`vendor_name` `UNKNOWN`, and at least four with more than one data
category.

## Rules for the data

- Every company is fictional. Do not use real company or product names.
- Every domain ends in `.example`.
- Senders use the company's domain, `pharma.example`, unless the email is
  forwarded from someone else at the same company.
- Each email has a unique `message_id` of the form
  `<eval-NN@pharma.example>`, and an `id` of the form `eval-NN`, which says
  nothing about the labels.

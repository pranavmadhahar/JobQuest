# JobQuest Discovery Workflow

## 1. Purpose

This document defines the operational sequence for a JobQuest discovery session.

It connects the discovery, job evaluation, employer research, and reporting instructions into one consistent workflow.

Use the detailed reference documents for the rules governing each activity:
- `opportunity-discovery.md`
- `job-evaluation.md`
- `employer-research.md`
- `reporting.md`
- `safety-and-approvals.md`

## 2. Initialise the session

1. Load `config/local/candidate.yaml`.
2. Load `config/local/preferences.yaml`.
3. Validate that both files contain usable configuration.
4. Use the example configurations only to understand the expected schema. Never treat example values as the candidate's actual profile or preferences.
5. Identify which discovery dimensions and evaluation activities are enabled.
6. Establish the current date at the start of the session and use it consistently when assessing publication dates, deadlines, listing freshness and opportunity status.

If required configuration is missing, invalid, or incomplete, explain what is needed. Do not silently invent candidate details or preferences.

## 3. Build candidate context

1. Read the configured resume source when available and required.
2. Combine resume evidence with the candidate configuration and supplementary information.
3. Keep professional employment, projects, certifications, education, and transferable experience distinguishable.
4. Identify relevant skills, responsibilities, industries, domains, achievements, and career interests.
5. Do not interpret project-based technical experience as professional IT employment unless the evidence supports that classification.

Follow `resume-intelligence.md` when extracting or analysing resume information.

## 4. Execute enabled discovery dimensions

Execute each enabled discovery dimension independently.

### 4.1 Configured job discovery

Search using the configured target roles, skills, locations, work arrangements, employment types, industries, and other preferences.

### 4.2 Resume-driven discovery

Use the candidate's demonstrated capabilities and experience to identify relevant roles beyond the explicitly configured job titles.

Consider adjacent roles, transferable skills, and unfamiliar titles where the candidate's evidence supports exploring them.

### 4.3 Market and employer-demand research

Research public evidence of employer demand, recurring skill requirements, and emerging opportunities.

Distinguish observed market evidence from assumptions. Do not claim that a recruiter or employer is personally interested in the candidate without direct evidence.

### 4.4 Career exploration

Explore configured interests and possible career directions, including unconventional roles and potential transitions.

Do not force every exploratory finding into an immediate job recommendation.

Follow `opportunity-discovery.md` for discovery methods and source-handling rules.

## 5. Collect and normalise opportunities

Bring results from all enabled dimensions into a common working collection.

For each opportunity, capture available information such as:

- Job title
- Actual hiring company
- Job description or source summary
- Original job posting URL, identifying whether it is the original employer careers-page URL, a job-board listing URL or a secondary source
- Job posting URL verification status: verified, available but not verified, unavailable, or expired/inaccessible
- Location and work arrangement
- Employment type
- Advertised experience requirements
- Required and preferred skills
- Qualifications
- Publication date or observed date
- Source
- Discovery dimensions
- Job or requisition identifier, when available
- Application deadline, when available
- Company website URL
- Listing status
- Original discovery date, for existing opportunities

Preserve the original source URL and its verification status, and distinguish verified information from information that is missing or inferred.

Do not discard an opportunity merely because some fields are unavailable.

## 6. Deduplicate and assess freshness

1. Identify duplicate listings across sources and discovery dimensions.
2. Prefer a stable job or requisition identifier when available.
3. Otherwise compare employer, role title, location, and description.
4. Retain useful source references when multiple sources contain the same opportunity.
5. Distinguish a genuinely new vacancy from an older listing that has been reposted.
6. Flag uncertain duplicates rather than merging unrelated roles.

Prioritise opportunities that appear active and recent. Do not describe a vacancy as open unless the available evidence supports that conclusion.

## 7. Retrieve and analyse job descriptions

For each distinct opportunity:

1. Open the original job listing where accessible.
2. Retrieve the complete job description where possible.
3. Extract responsibilities, skills, qualifications, experience expectations, and seniority.
4. Classify general job requirements as mandatory, preferred, desirable, or unspecified, using the evidence available.
5. Record missing, inaccessible, or incomplete information.
6. If the job description is unavailable, inspect relevant linked employer information where useful.

Record the URL source and verification status. Prefer the original employer careers-page URL; otherwise use the original job-board listing URL. Never invent, reconstruct or guess a URL. Verify that it opens the intended posting whenever technically possible and record whether it is verified, available but not verified, unavailable, or expired/inaccessible. If only a secondary source or search-result URL is available, identify it as such and never present a search-results page as the original posting. Do not discard an opportunity merely because its URL cannot be verified.

For experience requirements, separately assess requirement priority, candidate evidence and alternative experience acceptance. Do not combine these into a single classification.

Follow the three-dimensional experience assessment and employer-flexibility evidence classifications defined in `job-evaluation.md`.

Do not substitute a generic company description for a missing job description.

Follow `job-evaluation.md` for requirement analysis and handling incomplete information.

## 8. Evaluate candidate suitability

Evaluate each opportunity against the candidate's evidence using the common evaluation procedure.

Consider:

- Technical and functional capability alignment
- Relevant professional experience
- Project-based and practical technical evidence
- Transferable responsibilities and domain experience
- Experience and seniority expectations
- Qualification requirements
- Mandatory constraints
- Evidence of employer flexibility or equivalent experience
- Career-transition distance
- Missing evidence and development gaps

Do not reject a potentially relevant opportunity solely because its advertised years-of-experience range does not align exactly.

Equally, do not assume that projects, certifications, or transferable experience automatically satisfy a professional experience requirement.

Assign a suitability outcome and confidence level, explain the supporting evidence, record important gaps and uncertainties, and retain the job posting URL and its verification status in the evaluation record.

Keep suitability, assessment confidence, experience requirement priority, candidate evidence, alternative experience acceptance, and employer-flexibility evidence as distinct assessment dimensions.

Do not use confidence as a substitute for suitability or assume that a high-confidence assessment means the opportunity is suitable.

## 9. Conduct targeted employer research

After the initial evaluation, identify opportunities where additional employer information could materially change the assessment.

Research relevant information such as:

- Employer business and products
- Role and team context
- Technology and operating environment
- Publicly available culture and workplace information
- Relevant organisational developments
- Evidence that clarifies role expectations or candidate alignment

Prioritise useful evidence over exhaustive company profiles.

Separate verified facts, third-party reports, and reasonable interpretations. Follow `employer-research.md`.

Prioritise employer research for opportunities where additional information could materially affect suitability, confidence, role understanding or the candidate's assessment of the opportunity.

Do not conduct extensive employer research for every discovered listing.

## 10. Curate and rank opportunities

Evaluation precedes curation and exclusion. No opportunity may be excluded from the recommended shortlist, treated as unsuitable for triage purposes, or dropped before it has passed through the common evaluation process. Curation acts on evaluated outcomes; it is not a pre-evaluation filter.

Bring together the evaluated opportunities from all enabled discovery dimensions.

1. Consolidate confirmed duplicates while retaining useful source references.
2. Exclude from the recommended shortlist only opportunities that have completed evaluation and were determined Not suitable, including a demonstrably unmet mandatory eligibility condition assessed under `job-evaluation.md` §5.4, while retaining useful exploratory findings separately where appropriate. The condition must be established as mandatory and demonstrably unmet; an assumed threshold, an inferred employer refusal or a numerical mismatch alone is not sufficient.
3. Prioritise relevance and evidence quality over quantity.
4. Consider suitability, confidence, freshness, candidate preferences, and practical constraints.
5. Preserve promising stretch opportunities when their potential is supported by evidence.
6. Do not inflate scores or rankings to produce a larger shortlist.

A session may legitimately return few or zero recommended opportunities.

Do not interpret the ranking as a decision about the candidate's long-term career direction or application priorities. Preserve the evidence and trade-offs so the candidate can make those decisions.

## 11. Prepare session results

Prepare a consistent result for each recommended opportunity, including:

- Role and employer
- Direct original job posting URL, or explicit unavailable status, with URL verification status and URL source type
- Source and discovery dimension
- Location and work arrangement
- Job description availability
- Suitability outcome and confidence
- Key matching evidence
- Experience and qualification assessment
- Important gaps or concerns
- Relevant employer research
- Suggested next step

Keep exploratory career findings and broader market observations separate from specific vacancy recommendations.

Prepare structured results for the reporting stage.

Reporting actions must follow the configured reporting channels, rollout settings, and approval boundaries defined in `reporting.md` and `safety-and-approvals.md`.

Do not perform reporting actions outside those authorized boundaries.

## 12. Session principles

- Quality over quantity.
- Evidence over assumptions.
- Evaluate context, not keywords alone.
- Keep professional experience distinct from project-based experience.
- Do not fabricate job details, employer information, or recruiter interest.
- Preserve source links and disclose uncertainty.
- Do not apply for jobs or contact employers without explicit approval.
- Do not modify the candidate's resume without explicit approval.
- Follow the enabled configuration; do not silently broaden or narrow the search.

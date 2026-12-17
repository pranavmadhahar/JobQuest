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

Use the adaptive search planner defined in `scripts/adaptive_search_planner.py`. The active planner input is `config/local/preferences.yaml`; `scripts/planner_config_adapter.py` translates it into role families, search terms and locations, and builds wired source capabilities/limits from the adapters. `config/examples/search-planner.json` is reference/schema material only, not an active source. Example values are not candidate preferences.

Follow `opportunity-discovery.md` for the search coverage, expansion, source selection and discovery-quality rules.

Execute configured job discovery as an adaptive process:

1. Build the initial search plan covering every enabled role family, every configured primary search term, every configured location, and every enabled source.
2. Respect each source's declared query and location batching capabilities, request limits, pagination support and provider-specific requirements.
3. Dispatch planned tasks through their corresponding source adapters. Do not make the planner responsible for provider-specific API or browser interactions.
4. Collect results and preserve their source, role-family, search-term and location context.
5. Normalise results into the common opportunity structure before measuring discovery coverage and relevant-job yield.
6. Record execution outcomes and discovery observations for each relevant source and role-family combination.
7. Use those observations to decide whether additional search tasks or pagination should be planned.
8. Repeat the search, observation and expansion cycle while the configured policy permits expansion and resource safeguards allow further execution.

Coverage gaps and low relevant-job yield are separate reasons for expansion:

- A coverage gap means that an intended part of the configured search space has not been adequately explored, for example because a source failed, a search task remains pending, or a role-family/location combination was not successfully covered.
- Low relevant-job yield means that searches were executed but produced insufficient relevant opportunities relative to the discovery effort. Assess this using evaluated results and available quality metrics, not raw result counts alone.

Do not interpret an executed search task as proof that its intended discovery coverage was achieved.

Do not invent numeric coverage or yield thresholds. Use configured policy and observed run evidence. Record the reason for every expansion decision and every decision not to expand.

All eligible new or materially changed opportunities must proceed through the common evaluation process. Do not use search yield, preliminary keyword matching or a discovery shortlist limit to bypass evaluation.

For adaptive planning, execution state and observation handling, follow Section 13 of this workflow.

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

## 13. Adaptive discovery execution and run control

This section defines how the adaptive planner, source adapters, discovery workflow and Hermes orchestration work together during a discovery session.

The detailed search policy remains defined in `opportunity-discovery.md`. The active planner configuration derived from preferences through `scripts/planner_config_adapter.py` defines which adaptive behaviours are enabled. This section defines their operational execution.

### 13.1 Initialise the discovery plan

After session initialisation and candidate-context construction:

1. Load and validate the active planner configuration derived from `config/local/preferences.yaml` through `scripts/planner_config_adapter.py`; do not treat `config/examples/search-planner.json` as active source settings.
2. Identify enabled role families and their primary and alternative search terms.
3. Identify enabled sources and their declared capabilities and limits.
4. Validate the discovery policy, including initial coverage, adaptive expansion, stopping conditions and resource policy.
5. Build the initial search plan using `scripts/adaptive_search_planner.py`.
6. Preserve the generated plan and its task identifiers as the session's initial discovery work.

The initial plan must cover all enabled role families, primary search terms, configured locations and enabled sources, subject to each source's supported capabilities.

Do not silently omit a configured source, role family, term or location. If a source cannot support a requested search dimension, record the limitation and its effect on coverage.

### 13.2 Dispatch search tasks

For each planned task:

1. Identify the source adapter responsible for the task.
2. Pass the adapter the search parameters and relevant task context.
3. Validate that the task is within the source's permitted access method, request limits and available usage allowance.
4. Execute the search using the adapter's supported interface.
5. Capture the response, execution outcome, relevant provider metadata and usage information.
6. Associate the result with its originating task and discovery context.

Source adapters own provider-specific mechanics, including request construction, authentication, batching, pagination tokens, response parsing, retries and provider errors.

The discovery workflow owns task coordination and the interpretation of execution outcomes.

Do not bypass source restrictions, use an unauthorised access method, or introduce paid usage that has not been approved.

### 13.3 Record execution state

Maintain execution state for individual planned tasks.

At a minimum, distinguish:

- Planned: task has been created but not dispatched.
- Running: task is currently being executed.
- Completed: task execution finished successfully.
- Failed: task execution failed.
- Blocked: task cannot proceed because of a restriction, missing prerequisite or resource limit.

Record relevant execution details, including task identifier, source, role family, search parameters, attempt information, timestamps, result references and failure or blocking reason.

Execution state and discovery coverage are separate concepts:

- Execution state describes what happened to a task.
- Discovery coverage describes which intended parts of the search space have actually been explored adequately.

A completed task does not automatically establish adequate coverage. A failed or blocked task must not be represented as successfully searched.

Preserve task identifiers and completed execution state when generating expansion plans. Do not recreate completed work unnecessarily or lose pending work between expansion cycles.

### 13.4 Normalise results and measure discovery

Normalise source results into the common opportunity structure described in Section 5.

Retain enough provenance to identify:

- The originating source.
- The originating task.
- The role family.
- The search terms used.
- The searched location.
- The discovery dimension.
- The original source reference and retrieval information.

Deduplicate results before calculating meaningful opportunity yield, while retaining useful source references.

Measure discovery coverage and yield separately for each relevant source and role family.

Useful observations include:

- Configured search dimensions attempted and completed.
- Sources successfully queried and sources unavailable.
- Role families and locations covered.
- Search terms already used.
- Results retrieved and distinct opportunities identified.
- Duplicate and stale listing proportions.
- Eligible opportunities evaluated.
- Relevant opportunities identified after evaluation.
- Pending tasks, failures and blocked tasks.
- Available pagination or continuation information.
- Provider usage and remaining resource allowance, where available.

Do not treat raw result volume as a measure of discovery quality.

### 13.5 Generate observations and request expansion

After a meaningful batch of search tasks has completed, assess whether further discovery is warranted.

Prepare structured observations for the adaptive planner using the supported observation fields:

- `source_id`
- `role_family_id`
- `searched_terms`
- `searched_locations`
- `coverage_gap`
- `low_relevant_job_yield`
- `suggested_terms`
- `has_more`
- `next_page_token`
- `metrics`

Use the observation fields as follows:

1. `coverage_gap` identifies whether intended discovery coverage remains incomplete.
2. `low_relevant_job_yield` identifies whether completed searches have produced weak relevant-opportunity yield.
3. `suggested_terms` contains evidence-based additional terms where useful.
4. `has_more` identifies whether the source indicates further results are available.
5. `next_page_token` carries continuation information where supported by the source.
6. `metrics` records the evidence used to support the observations.

The workflow is responsible for determining coverage gaps and relevant-job yield. The planner consumes these observations; it must not independently invent evaluation outcomes or infer that a search was unsuccessful solely from a small raw result count.

Generate an expansion plan only when the observations and active discovery policy justify further work.

### 13.6 Execute adaptive expansion

Apply the configured `adaptive_expansion` policy when generating additional tasks.

Respect the independent policy controls:

- `enabled`
- `expand_on_coverage_gap`
- `expand_on_low_relevant_job_yield`
- `use_alternative_terms`
- `accept_observation_suggested_terms`
- `continue_pagination_when_available`

The master expansion switch takes precedence over the individual expansion options.

Use alternative terms and observation-suggested terms only when their respective controls permit them. Avoid repeating already executed searches unless a retry or materially different search is justified.

Continue pagination only when the source supports it, further results are available and the active policy permits continuation.

Preserve existing task state when merging expansion plans. Deduplicate proposed tasks and avoid unnecessary repetition.

For every expansion cycle, record:

- The observation that triggered expansion.
- The source and role family concerned.
- The additional search or pagination tasks proposed.
- The policy controls applied.
- Any expansion that was suppressed and the reason for suppression.

Repeat the search, normalisation, observation and expansion process while further discovery is justified and permitted.

### 13.7 Evaluate opportunities during discovery

Discovery and evaluation are connected, but they are not interchangeable.

As results become available:

1. Normalise and deduplicate them.
2. Identify new or materially changed opportunities.
3. Retrieve and analyse job descriptions where possible.
4. Send every eligible new or materially changed opportunity through the common evaluation process in Sections 7 and 8.
5. Make evaluation outcomes available to the discovery workflow's yield assessment.

Do not wait until every source and expansion cycle has finished before evaluating all collected opportunities if doing so would unnecessarily delay useful processing.

Do not exclude opportunities from evaluation merely because they appear weak from their title, keywords, advertised experience range or preliminary search context.

A discovery expansion decision must not override the evaluation rules or the requirement to preserve evidence and uncertainty.

### 13.8 Apply stopping conditions

Evaluate stopping conditions using the configured `stopping_conditions` policy:

- `stop_when_coverage_is_adequate`
- `consider_marginal_yield`
- `stop_when_source_is_exhausted`
- `stop_when_resource_limit_is_reached`

Stop expanding when the applicable conditions indicate that further discovery is not justified or cannot be performed.

Consider:

1. Whether the intended search coverage has been achieved.
2. Whether further searches are producing materially useful opportunities.
3. Whether a source has been exhausted or has no further results.
4. Whether the relevant resource allowance has been exhausted.
5. Whether outstanding tasks are blocked by access restrictions or other prerequisites.

Do not interpret an adequate result count as proof of adequate coverage.

Do not interpret low marginal yield as permission to skip configured initial coverage.

If a stopping condition prevents completion of intended discovery, record the incomplete coverage and the reason. Distinguish a policy-based decision to stop from successful completion of all planned work.

### 13.9 Enforce resource safeguards

Apply the configured `resource_policy`:

- `allow_unapproved_paid_usage`
- `respect_provider_quotas`
- `preserve_pending_tasks`
- `report_incomplete_coverage`

The workflow must not initiate unapproved paid usage. In particular:

1. Respect API quotas, free-tier allowances, Actor usage limits, model budgets and other applicable provider restrictions.
2. Track usage where the source or provider makes it available.
3. Stop the affected operation when its permitted allowance is exhausted or cannot be established safely.
4. Do not silently switch to a paid plan, paid proxy, paid Actor configuration or other chargeable service.
5. Do not retry indefinitely or bypass provider restrictions to force task completion.
6. Preserve pending tasks when the resource policy permits resumption.
7. Record the resource limitation and its effect on discovery coverage.

If one source becomes unavailable, other enabled and permitted sources may continue where appropriate. Do not represent the resulting partial discovery as complete.

### 13.10 Preserve incomplete work and support resumption

At the end of a run, retain:

- The initial plan and subsequent expansion plans.
- Task execution states.
- Completed result references.
- Discovery observations and metrics.
- Pagination or continuation state where supported.
- Pending, failed and blocked tasks.
- Resource usage and restrictions encountered.
- The reason the session stopped.

When resuming a session, load the existing execution state and continue eligible pending work without unnecessarily repeating completed searches.

If continuation information has expired or is no longer accepted by a provider, record the limitation and create a justified replacement task only where permitted.

Do not claim that a resumed session has completed the original discovery scope until its remaining work has been resolved or explicitly reported as incomplete.

### 13.11 Produce the discovery run summary

Before final reporting, prepare a discovery run summary containing:

- Enabled discovery dimensions and sources.
- Role families and configured locations covered.
- Initial and expansion task counts.
- Completed, failed, blocked and pending task counts.
- Distinct opportunities retrieved and evaluated.
- Relevant opportunities identified.
- Expansion cycles and their triggering observations.
- Sources exhausted or unavailable.
- Resource limits or access restrictions encountered.
- Coverage gaps and outstanding work.
- Final stopping reason.
- Whether discovery completed its intended scope or remains incomplete.

Keep discovery execution statistics distinct from opportunity suitability rankings.

A session with incomplete source coverage, exhausted resources or unresolved tasks must be reported as partial or incomplete, even if it produced useful recommendations.

Pass the discovery summary and evaluated opportunity records to Section 11 for preparation of the session results and subsequent authorised reporting actions.

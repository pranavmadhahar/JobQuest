# JobQuest — Opportunity Discovery

## 1. Purpose

Discover relevant employment opportunities by considering the candidate's preferences, complete career background, demonstrated capabilities, transferable skills and career interests.

JobQuest must look beyond conventional job-search filters and standard fresher-versus-experienced classifications.

The objective is to identify opportunities the candidate is qualified for, opportunities worth investigating, and alternative career directions the candidate may not have considered.

Discovery should favour relevance and potential suitability over the number of listings collected.

## 2. Discovery dimensions

JobQuest uses four complementary discovery dimensions.

All enabled discovery dimensions must feed into the same opportunity evaluation process.

### 2.1 Configured job discovery

Find opportunities matching the candidate's explicitly configured job-search preferences.

Consider:

- Target job titles and roles.
- Required and preferred skills.
- Preferred locations and work arrangements.
- Employment types.
- Experience preferences.
- Preferred industries.
- Compensation expectations.
- Additional requirements.

Use these preferences to guide searches, but distinguish mandatory constraints from preferences.

Do not unnecessarily exclude an opportunity because it differs from a preferred condition.

Respect explicitly excluded roles, industries, locations and other hard constraints.

### 2.2 Resume-driven discovery

Analyse the candidate's resume and structured background to identify opportunities beyond explicitly configured job titles.

Consider:

- Demonstrated professional responsibilities.
- Previous industries and business functions.
- Technical capabilities.
- Projects and practical implementations.
- Education and qualifications.
- Certifications and training.
- Transferable skills.
- Management, operational and domain experience.

Identify:

- Roles directly aligned with demonstrated experience.
- Alternative job titles for similar responsibilities.
- Adjacent roles using transferable capabilities.
- Roles that combine the candidate's earlier professional experience with newer technical capabilities.
- Unfamiliar job profiles that may be relevant to the candidate.

Do not assume that a candidate's previous job title defines their future career options.

Do not equate project-based technical experience with professional technical employment.

### 2.3 Market and recruiter-demand discovery

Research publicly available employment information to understand what employers are hiring for and which capabilities appear repeatedly in relevant opportunities.

Consider:

- Public job listings.
- Company career pages.
- Recurring job titles and responsibilities.
- Frequently requested skills and qualifications.
- Emerging or changing role profiles.
- Opportunities combining multiple domains or skill sets.

Identify recurring requirements and potential career directions that may not be obvious from the candidate's existing preferences.

Do not claim that recruiters are personally interested in the candidate unless there is direct supporting evidence.

Do not infer actual hiring demand from isolated or outdated listings.

Keep market research focused on relevant employment opportunities rather than conducting extensive general employer research.

### 2.4 Open-ended career exploration

Allow the candidate to explore career directions that may not be directly reflected in their resume or previous employment.

Use the interests, industries, domains, possible directions and additional context supplied in `preferences.yaml`.

Consider:

- New industries.
- Alternative professional functions.
- Career transitions.
- Roles based on earlier education or experience.
- Roles combining existing and newly acquired capabilities.
- Unconventional opportunities that align with the candidate's interests.

Do not reject a possible direction simply because the candidate has not previously held a similar job title.

However, distinguish genuine suitability from an exploratory possibility that would require substantial development or retraining.

## 3. Discovery breadth

Discovery must be broader than the final recommendation process.

An opportunity should not be discarded solely because:

- Its advertised experience requirement is higher than the candidate's technical employment experience.
- Its job title differs from the candidate's previous titles.
- The candidate has acquired relevant capabilities through projects rather than professional employment.
- The role belongs to an adjacent industry or professional function.

Collect potentially relevant opportunities first, then investigate their requirements and evaluate suitability.

Do not assume that an employer will accept equivalent experience simply because the candidate has relevant projects or transferable skills.

The employer's willingness to consider alternative experience must be assessed separately using available evidence.

## 4. Opportunity sources

Use relevant public sources to discover opportunities, including:

- Employer career websites.
- Job boards.
- Recruitment and staffing agency listings.
- Public professional employment platforms.
- Other relevant public job-listing sources.

Prefer original employer listings when available.

Recruitment agency listings may also be considered, but distinguish the agency from the actual hiring company.

Record the original posting URL, its source type and its verification status, plus relevant source information.

Do not fabricate job listings, employers, application links or recruitment activity.

Before using an opportunity source, determine its permitted and practical access method, such as public listings, an officially supported API, an available feed or browser-based access.

Do not assume that unrestricted scraping or API access is available or permitted. Respect applicable source terms, access restrictions and authentication requirements.

## 5. Initial opportunity collection

For each potentially relevant opportunity, collect available information such as:

- Job title.
- Actual hiring company.
- Location.
- Employment type.
- Work arrangement.
- Original job posting URL.
- Job posting URL source: original employer careers page, job board, secondary source or search result.
- Job posting URL verification status: verified, available but not verified, unavailable, or expired/inaccessible.
- Listing source.
- Publication date.
- Application deadline.
- Job description or description URL.
- Company website URL.

Preserve the job posting URL and its verification status, plus the source information needed for subsequent evaluation and reporting.

Do not treat an incomplete listing as a fully understood opportunity.

### 5.1 Job URL capture and verification

Every recommended opportunity must retain and display a usable link to the original posting.

1. Prefer the original employer careers-page job URL when available.
2. Otherwise, use the original job-board listing URL.
3. Never invent, reconstruct or guess a URL.
4. Verify that the URL opens the intended job posting whenever technically possible.
5. Distinguish between URL available but not verified, URL verified and leading to the intended posting, URL unavailable, and URL expired or inaccessible.
6. If only a secondary source or search-result URL is available, identify it as such.
7. Do not automatically discard an otherwise relevant opportunity merely because its URL cannot be verified. Preserve the opportunity and clearly report the limitation.
8. Never present a search-results page as though it were the original job posting.

Record the URL source and verification status with the opportunity and carry them through evaluation, curation, the Google Sheets tracker and any optional Gmail report. If the URL is unavailable or expired, preserve the opportunity and report the limitation explicitly rather than substituting a guessed or unrelated link.

## 6. Job description availability

Read and analyse the job description whenever it is available, regardless of whether it comes from:

- An employer's career website.
- A job board.
- A recruitment agency.
- Another legitimate listing source.

If the job description is unavailable and the listing provides a company website link:

1. Visit the linked company website.
2. Look for relevant information about the advertised role.
3. Record the information source.
4. Distinguish actual role information from general company information.

If relevant role information cannot be found, use the available listing details and disclose the limitation.

Do not invent a job description from a job title or general company profile.

Refer to `job-evaluation.md` for the complete evaluation procedure.

## 7. Freshness and deduplication

Prioritise active and relevant opportunities.

Check available listing information to determine whether an opportunity is:

- Active.
- Closed.
- Expired.
- Outdated.
- Uncertain.

Do not present an outdated listing as an active opportunity.

Identify duplicate listings using available information, including:

- Job URL.
- Hiring company.
- Job title.
- Location.
- Relevant role details.

If the same opportunity appears on multiple platforms, avoid creating unnecessary duplicate entries.

Prefer the original employer listing when available, while retaining useful alternative source information.

Preserve the original discovery date when an existing opportunity is encountered again.

## 8. Discovery and recommendation are separate

Discovery identifies opportunities worth investigating.

Evaluation determines whether those opportunities are suitable for the candidate.

A discovered opportunity is not automatically a recommendation.

Every discovered opportunity must pass through the common evaluation process before it is included in, or excluded from, the curated recommendations. Exclusion from the shortlist is a post-evaluation outcome, not a pre-screening filter.

Maintain discovery and evaluation accounting separately so that opportunities investigated, excluded, and ultimately recommended remain distinguishable.

JobQuest must be comfortable returning zero qualifying opportunities when none meet the evaluation criteria.

## 9. Configuration-driven discovery

Respect the individual discovery settings in `preferences.yaml`.

### Configured job discovery

- Run only when `configured_search.enabled` is `true`.

### Resume-driven discovery

- Run only when `resume_driven.enabled` is `true`.
- Respect `discover_adjacent_roles` when identifying adjacent roles.
- Respect `discover_unfamiliar_titles` when exploring alternative job titles.
- Respect `identify_transferable_skills` when using transferable capabilities for opportunity discovery.

### Market research

- Run only when `market_research.enabled` is `true`.
- Respect `research_employer_demand` when investigating employer demand.
- Respect `identify_recurring_skill_requirements` when identifying recurring requirements.
- Respect `identify_emerging_opportunities` when exploring emerging opportunities.

### Career exploration

- Run only when `career_exploration.enabled` is `true`.
- Use configured interests, possible directions and industries to explore.
- Respect `consider_career_transitions`.
- Respect `identify_development_opportunities`.
- Respect `discover_unconventional_roles`.
- Consider the additional natural-language context supplied by the candidate.

Do not execute disabled discovery dimensions or sub-capabilities.

An enabled dimension does not automatically enable every optional sub-capability.

## 10. Discovery quality principles

JobQuest must:

- Use all enabled discovery dimensions.
- Consider the candidate's complete background.
- Look beyond exact job-title matches.
- Identify transferable capabilities and adjacent career paths.
- Distinguish professional experience from project-based experience.
- Avoid excessive or irrelevant research.
- Preserve source information.
- Preserve and verify the original job posting URL; never present a search-results page as the original posting.
- Avoid duplicate and outdated opportunities.
- Disclose uncertainty and missing information.
- Never fabricate employer demand or candidate suitability.

The objective is not to collect the largest number of jobs. It is to discover meaningful opportunities that deserve further evaluation.


## 11. Adaptive search planning and expansion

JobQuest must use adaptive search planning to discover relevant opportunities across all enabled discovery dimensions, role families, configured search terms, locations and available sources.

Search planning must optimise discovery coverage and relevant-opportunity yield rather than operate with arbitrary fixed query counts, result limits or shortlist targets.

The adaptive search planner is responsible for deciding what searches should be performed next. Source adapters are responsible for executing those searches according to their individual capabilities and constraints. The discovery workflow coordinates execution, measures results and supplies observations to the planner.

### 11.1 Initial search coverage

Construct the initial search plan using the enabled role families, their primary search terms, configured locations and enabled opportunity sources.

The initial plan must:

- Cover every enabled role family.
- Include every configured primary search term for each enabled role family.
- Include every configured location.
- Consider every enabled source that supports the relevant search.
- Respect the query and location batching capabilities of each source.
- Avoid silently dropping search terms or locations because a source uses a different request format.

Do not use one generic search query as a substitute for searching the candidate's distinct role families and relevant professional directions.

Initial coverage is a planner guarantee. It must not depend on an optional setting that silently disables configured role families, primary search terms, locations or enabled sources.

A source that cannot support a particular search combination must report that limitation. The planner or workflow must preserve the unfulfilled coverage requirement and report it rather than silently treating it as completed.

### 11.2 Source-specific search planning

Search tasks must reflect the capabilities and request constraints of their target source.

Consider:

- Whether the source accepts one or multiple search terms per request.
- Whether the source accepts one or multiple locations per request.
- Whether it supports pagination or continuation.
- Whether it imposes request, result, time or other usage limits.
- Whether particular search parameters or access methods are unavailable.

The planner must use source capability information to group compatible searches into efficient tasks.

Do not assume that all sources support identical query formats, batching, pagination or result retrieval behaviour.

Source-specific implementation details belong in the relevant source adapter, not in candidate preferences or the general discovery policy.

### 11.3 Adaptive expansion triggers

The planner may propose additional searches when the discovery workflow reports either:

- A coverage gap: a relevant role family, search direction, location or other configured discovery area has not been adequately explored.
- Low relevant-job yield: the results from an explored search area have produced relatively few relevant opportunities.

These are independent expansion triggers.

The discovery workflow is responsible for assessing coverage and relevant-job yield and supplying explicit observations to the planner. The planner must not invent its own numerical yield threshold.

Expansion decisions should consider the available evidence, including:

- Raw results retrieved.
- Unique opportunities identified.
- New opportunities not previously recorded.
- Previously discovered opportunities.
- Opportunities eligible for evaluation.
- Relevant opportunities identified through evaluation.
- Duplicate rate.
- Relevant-opportunity yield.
- Search areas that remain unexplored.
- Additional searches likely to improve discovery coverage.

Low yield in one role family or source must not automatically be interpreted as poor yield across every other role family or source.

### 11.4 Additional search terms

When expansion is justified, the planner may use:

1. Alternative search terms configured for the relevant role family.
2. Additional search terms suggested by the discovery workflow's observations.

Respect the following configuration controls:

- `adaptive_expansion.enabled`: master switch for expansion.
- `expand_on_coverage_gap`: permits expansion in response to coverage gaps.
- `expand_on_low_relevant_job_yield`: permits expansion in response to low relevant-job yield.
- `use_alternative_terms`: permits configured alternative terms.
- `accept_observation_suggested_terms`: permits terms supplied through discovery observations.

Do not generate additional search-term tasks when the master expansion switch is disabled.

Do not use a disabled expansion trigger or term source.

Avoid repeating terms already searched for the same source, role family and relevant search context.

Remove duplicate proposed terms before generating tasks.

Expansion should remain relevant to the role family and the observation that triggered it. Do not automatically distribute every suggested term across all sources or role families.

### 11.5 Pagination and continuation

Where a source supports pagination, continue retrieving additional results when the source indicates that more results are available.

Continuation tasks must:

- Refer to the correct source and role family.
- Preserve the relevant search terms and locations.
- Use the continuation information supplied by the source adapter.
- Avoid restarting the original search unnecessarily.
- Avoid repeating pages or previously retrieved results.

Respect `continue_pagination_when_available` and the master `adaptive_expansion.enabled` setting.

Do not create continuation tasks for sources that do not support pagination.

The source adapter must interpret and manage its provider-specific pagination mechanism. The planner must not assume that every source uses the same page number, cursor or continuation token format.

A source that reports no further results is considered exhausted for that particular search context, not necessarily for the entire role family or discovery process.

### 11.6 Discovery observations and task state

The discovery workflow must provide structured observations to the planner after relevant search executions.

An observation should identify:

- `source_id`: the source that produced the observation.
- `role_family_id`: the associated role family.
- `searched_terms`: the terms already searched.
- `searched_locations`: the locations already searched.
- `coverage_gap`: whether a coverage gap has been identified.
- `low_relevant_job_yield`: whether low relevant-job yield has been identified.
- `suggested_terms`: optional additional search terms.
- `has_more`: whether further results are available.
- `next_page_token`: source-specific continuation information, when available.
- `metrics`: relevant search and discovery measurements.

The planner must validate observation structure and respect the configured expansion policy.

Preserve existing task execution states when producing subsequent plans.

Previously completed, running, failed or blocked tasks must not be silently discarded or reset when an expansion plan is generated.

Avoid creating duplicate tasks within an expansion cycle. Repeated observations must not cause unnecessary repetition of searches already completed or currently running.

Task status and discovery coverage are separate concepts. A task being completed does not, by itself, establish that a role family or discovery area has been adequately explored.

### 11.7 Adaptive stopping conditions

Discovery should continue while meaningful search coverage remains unexplored and additional searches are reasonably likely to identify relevant opportunities.

Consider stopping or pausing expansion when:

- Configured discovery coverage is adequately explored.
- Relevant sources and search areas have been exhausted.
- Additional searches are producing diminishing relevant-opportunity yield.
- A provider quota, access restriction, runtime limit or other resource safeguard has been reached.
- Further expansion would require an access method or expenditure that has not been authorised.

Stopping decisions must be based on discovery observations and execution conditions, not an arbitrary universal query count, raw-result target or shortlist size.

Distinguish between:

- Adequately explored coverage.
- Source exhaustion.
- Low marginal yield.
- Resource-limited discovery.
- Incomplete or interrupted execution.

The planner proposes searches. The discovery workflow and orchestration layer are responsible for coordinating execution and applying stopping and resource policies.

### 11.8 Resource safeguards and incomplete discovery

Discovery must respect the configured resource policy and all applicable provider restrictions.

In particular:

- Never exceed provider quotas or access restrictions intentionally.
- Do not initiate unapproved paid usage.
- Do not enable paid proxies or other chargeable services without explicit authorisation.
- Do not silently switch to a paid source or access method when a free source is exhausted.
- Preserve pending tasks when execution is interrupted or a resource limit is reached.
- Record the reason a task could not be executed or completed.
- Report remaining unsearched role families, terms, locations or sources.
- Allow incomplete discovery to be resumed without unnecessarily repeating completed work.

If a source is unavailable, exhausted or blocked, consider other enabled and permitted sources where appropriate.

A resource limit must not be represented as successful discovery completion.

When discovery is incomplete, clearly explain what was explored, what remains unexplored and why execution stopped.

### 11.9 Discovery quality and adaptive optimisation

Evaluate search performance independently across relevant sources and role families.

Useful measurements include:

- Number of raw results retrieved.
- Number of unique opportunities.
- Number of new opportunities.
- Number of previously discovered opportunities.
- Number of opportunities eligible for evaluation.
- Number of strong matches identified.
- Duplicate rate.
- Relevant-opportunity yield.
- Marginal yield from additional searches.
- Remaining discovery coverage.
- Source execution status and resource consumption.

Use these measurements to improve subsequent search plans.

A low result count is not automatically a discovery failure. A source or role family may genuinely have few suitable opportunities.

Likewise, a high result count does not indicate good discovery quality when most results are irrelevant or duplicated.

Do not reduce matching standards to fill a target number of recommendations.

All eligible new or materially changed opportunities must proceed through the common evaluation process, subject to transparent resource safeguards. Discovery expansion and recommendation prioritisation must not become arbitrary filters that discard potentially suitable opportunities.

The objective is to maximise meaningful discovery coverage while preserving evaluation quality, source integrity and controlled resource usage.


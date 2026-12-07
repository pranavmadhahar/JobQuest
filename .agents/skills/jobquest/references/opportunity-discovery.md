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

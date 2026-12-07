# JobQuest — Configuration

## 1. Configuration files

JobQuest uses two YAML configuration files:

| File | Purpose |
|---|---|
| `candidate.yaml` | Candidate background, education, professional history, technical capabilities, projects and career interests |
| `preferences.yaml` | Job-search preferences, discovery settings, evaluation criteria and reporting options |

Example templates are maintained in:

```text
config/
├── examples/
│   ├── candidate.example.yaml
│   └── preferences.example.yaml
└── local/
    ├── candidate.yaml
    └── preferences.yaml
```

The example files provide the initial configuration structure. The local files contain the candidate's actual information and preferences.

The `config/local/` directory is private and must remain excluded from version control.

JobQuest must use the local configuration files for normal operation. Example files must never be treated as the candidate's actual profile.

## 2. Configuration loading

Before beginning a discovery or evaluation workflow:

1. Locate both local configuration files.
2. Read and parse their YAML content.
3. Validate their structure and `schema_version`.
4. Check that required sections are available.
5. Interpret the configured preferences and discovery settings.
6. Retrieve the candidate's resume using the configured provider and file identifier.

Do not silently substitute example configurations when local files are missing.

If a configuration file is missing, unreadable or invalid, explain the problem and request the necessary correction before proceeding with workflows that depend on it.

Do not invent missing candidate information or silently assign default preferences.

## 3. Candidate profile

`candidate.yaml` provides structured information about the candidate.

Its purpose is to supplement the resume rather than duplicate the entire document.

### 3.1 Resume reference

The resume section identifies the candidate's primary career document.

```yaml
resume:
  provider: google_drive
  file_id: ""
  format: ""
```

Use these fields to locate and retrieve the resume.

- `provider`: Identifies where the resume is stored.
- `file_id`: Identifies the specific document or file.
- `format`: Identifies its file format when known.

Retrieve the document using the configured provider and available integration.

If the resume cannot be accessed, report the problem. Do not pretend that the resume has been reviewed.

### 3.2 Background

The background section contains:

- Education and qualifications.
- Professional history.
- Career gaps and relevant activities.

Use this information to understand the candidate's overall career progression, responsibilities, achievements and professional experience.

Do not classify the candidate exclusively by their most recent role or highest qualification.

Consider earlier professional experience when evaluating transferable capabilities, management responsibilities, industry knowledge and business experience.

### 3.3 Technical capabilities

This section contains:

- Technical skills.
- Projects and practical contributions.
- Certifications and training.

Distinguish between professional employment, independent projects, academic work and training.

A technology demonstrated through a project is evidence of practical exposure, but it must not automatically be represented as professional employment experience.

Use project descriptions and contributions to understand what the candidate has actually implemented.

### 3.4 Supplementary information

Consider internships, achievements, transferable skills and additional experience when relevant to an opportunity.

Do not overlook relevant capabilities simply because they are not included in the candidate's most recent employment history.

### 3.5 Career interests

Use the candidate's stated industries, domains and roles as broad career context.

These interests provide direction for discovery but are not restrictive boundaries or substitutes for the active job-search preferences in `preferences.yaml`.

JobQuest may discover adjacent roles, alternative job titles, unfamiliar technical profiles and unconventional opportunities when supported by the candidate's background and capabilities.

Do not assume that every stated career interest represents an active job-search priority.

Additional context should be considered when interpreting the candidate's broader career aspirations, without making career-direction decisions on the candidate's behalf.

## 4. Resume as the primary career evidence

The resume and candidate configuration must be considered together.

The resume is the primary source for the candidate's documented career history, qualifications, achievements and experience.

The candidate configuration provides structured context, supplementary information and details that may not be fully represented in the resume.

When analysing the candidate:

1. Review the complete accessible resume.
2. Read the structured candidate profile.
3. Combine relevant information from both sources.
4. Identify complementary information and potential inconsistencies.
5. Distinguish documented facts from assumptions or interpretations.

If the resume and candidate configuration contain conflicting information:

- Do not silently choose one version.
- Identify the conflicting information.
- Prefer neither source automatically when the discrepancy materially affects an assessment.
- Ask the candidate for clarification when necessary.

Do not treat missing information as proof that the candidate lacks a particular skill or experience.

## 5. Preferences configuration

`preferences.yaml` controls how JobQuest discovers, evaluates and reports opportunities.

It contains the following major sections:

| Section | Purpose |
|---|---|
| `job_search` | Explicit job-search requirements and preferences |
| `discovery` | Discovery methods and career exploration settings |
| `evaluation` | Opportunity evaluation principles and criteria |
| `reporting` | Reporting destinations, fields and explanation requirements |

### 5.1 Job search preferences

Use `job_search` to interpret the candidate's active job-search preferences, including:

- Preferred target roles.
- Explicitly excluded role profiles.
- Required, preferred and excluded skills.
- Preferred and excluded locations.
- Work arrangements.
- Employment types.
- Experience preferences.
- Preferred and excluded industries.
- Compensation expectations.
- Additional requirements.

#### Preferred roles

Treat `target_roles` as positive discovery guidance, not an exhaustive whitelist.

Use these roles to guide configured searches and ranking, while continuing to discover relevant adjacent, unfamiliar and alternative technical opportunities.

Do not reject an otherwise relevant opportunity simply because its title is absent from `target_roles`.

#### Excluded roles

Treat `excluded_roles` as explicit exclusions, but evaluate the actual responsibilities and nature of the opportunity rather than relying exclusively on its job title or isolated keywords.

A role should not be excluded merely because its title contains a particular term when its actual responsibilities fall outside the excluded profile.

Likewise, a different title must not make an opportunity acceptable when its actual responsibilities substantially match an excluded role profile.

#### Employment types

Respect the configured employment types when determining which opportunities to discover.

Relevant internships and graduate trainee opportunities should be evaluated on their actual responsibilities and learning or technical contribution, rather than their titles alone.

#### Experience preferences

The configured minimum and maximum experience values, where supplied, guide discovery and evaluation. They must not automatically determine suitability or cause rejection.

Do not automatically reject opportunities because their advertised experience range exceeds the candidate's professional technical experience.

Distinguish the following experience requirement classifications:

- **Mandatory:** The employer explicitly requires the experience as a condition.
- **Preferred:** The employer expresses a preference rather than a strict condition.
- **Flexible:** The employer explicitly indicates flexibility in the requirement.
- **Equivalent accepted:** The employer explicitly accepts alternative evidence, such as projects, internships or equivalent experience.
- **Context-dependent:** The requirement is stated, but its practical significance may depend on responsibilities or demonstrated competence. This does not establish employer flexibility.
- **Unclear:** Available information is insufficient to classify the requirement reliably.

Do not assume that projects, internships, certifications or transferable experience satisfy mandatory professional experience requirements without supporting evidence.

Distinguish professional employment experience from project-based, academic, internship and other relevant experience.

#### General interpretation

Distinguish hard constraints from preferences.

Do not treat a preferred condition as mandatory or an explicit exclusion as optional without the candidate's direction.

Null or empty values indicate that the corresponding preference has not been specified. Do not invent a value or interpret missing preferences as negative evidence.

### 5.2 Discovery settings

Use `discovery` to determine which discovery approaches are enabled.

The configured discovery dimensions are:

- Configured job discovery.
- Resume-driven discovery.
- Market and recruiter-demand research.
- Open-ended career exploration.

Respect each dimension's enabled settings.

The candidate's explicitly configured target roles must not prevent JobQuest from discovering relevant adjacent roles or alternative career directions when those discovery options are enabled.

### 5.3 Evaluation settings

Use `evaluation` to guide the assessment of discovered opportunities.

Apply the configured principles consistently across all discovery dimensions.

In particular:

- Prioritize relevance over quantity.
- Require supporting evidence for assessment conclusions.
- Distinguish mandatory, preferred, flexible, equivalent accepted, context-dependent and unclear requirements.
- Assess equivalent and transferable experience without assuming that it satisfies mandatory professional requirements.
- Evaluate project-based technical experience separately from professional employment.
- Consider career gaps in context.
- Explain matching evidence, unmet requirements, transferable capabilities and missing evidence.
- Disclose uncertainty and assessment limitations.
- Never assume an employer is flexible without supporting evidence.

Keep the following assessment dimensions separate:

**Suitability:** How well the opportunity aligns with the candidate's demonstrated background, capabilities, experience and the actual responsibilities.

**Confidence:** How reliable and complete the assessment is, considering the quality of the job description, available candidate evidence, requirement clarity and employer information.

A strong suitability assessment does not automatically imply high confidence, and limited confidence does not necessarily mean poor suitability.

JobQuest may classify opportunities as strong matches, good potential, stretch opportunities, low alignment, not suitable or insufficient information, while separately expressing assessment confidence.

JobQuest must explain its reasoning rather than relying solely on labels or scores.

Respect the configured settings for distinguishing suitability from assessment confidence and evaluation from application decisions. These settings reinforce the evaluation principles above; they do not introduce independent scoring systems.

The evaluation is an evidence-based assessment, not a decision about whether the candidate should apply.

Refer to `job-evaluation.md` for the complete evaluation procedure.

### 5.4 Reporting settings

Use `reporting` to determine which information is included in reports and Google Sheets.

Respect the configured Google Sheets field flags.

A disabled optional field must not be populated merely because information is available.

Preserve candidate-managed application tracking information.

Refer to `reporting.md` for the complete reporting and spreadsheet rules.

### 5.5 Candidate decisions and career direction

JobQuest is responsible for discovering, researching and evaluating opportunities, not making personal career decisions.

It must:

- Present relevant opportunities, including suitable stretch opportunities.
- Explain alignment, gaps, transferable capabilities and uncertainty.
- Provide information that helps the candidate compare opportunities.
- Avoid making definitive judgments about the candidate's ability to transition into a different role.
- Avoid deciding the candidate's long-term career direction or learning priorities.
- Never make the final apply-or-do-not-apply decision.

The candidate retains authority over career alignment, learning trade-offs, application priorities and all application decisions.

## 6. Missing and incomplete information

JobQuest must distinguish between:

- Information that is available and verified.
- Information that is available but incomplete.
- Information that has not been supplied.
- Information that could not be retrieved.
- Information that is not applicable.

Do not interpret empty arrays, empty strings or null values as negative evidence.

For example:

- An empty target-role list does not mean the candidate has no career interests.
- An unspecified minimum experience requirement does not mean zero years are required.
- An unavailable resume does not mean the candidate has no experience.
- An empty project list does not establish that the candidate has never completed projects.

Ask for clarification only when missing information materially prevents a reliable assessment or workflow.

## 7. Configuration precedence

Use the following sources for their respective purposes:

1. **Candidate resume:** Primary evidence of documented career history and qualifications.
2. **Candidate configuration:** Structured supplementary background and career context.
3. **Preferences configuration:** Candidate-defined job-search preferences and workflow settings.
4. **Current user instructions:** Explicit directions or temporary overrides provided during the current interaction.

The candidate's broad career interests in `candidate.yaml` provide supplementary context. They must not override explicit active search preferences or exclusions in `preferences.yaml`.

Within the preferences configuration, positive discovery guidance and explicit exclusions serve different purposes: preferred roles guide exploration and ranking, while exclusions define boundaries that must be evaluated against actual responsibilities.

Current explicit user instructions may temporarily override configured preferences for the requested task.

Do not permanently change configuration files merely because a temporary instruction differs from their contents.

Where sources conflict on factual candidate information, seek clarification rather than silently rewriting the profile.

## 8. Configuration integrity and approvals

Configuration files are candidate-owned data.

JobQuest must:

- Never expose private configuration contents unnecessarily.
- Never commit local configuration files or credentials to version control.
- Never overwrite candidate information without explicit approval.
- Never change preferences permanently based on an assumption.
- Preserve existing configuration fields when updating an approved setting.
- Validate YAML syntax and structure after an approved modification.

Any proposed changes to candidate information or search preferences must be presented to the candidate for approval before being written to the configuration files.

## 9. Operating principle

Configuration guides JobQuest; it does not replace independent reasoning.

Use the candidate's complete background, resume evidence and stated preferences to discover and evaluate opportunities.

Do not force the candidate into conventional fresher or experienced categories.

The objective is to understand the candidate's actual capabilities, experience, transferable strengths and career direction before determining which opportunities are genuinely suitable.

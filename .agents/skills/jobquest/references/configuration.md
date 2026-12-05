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

Use the candidate's stated industries, domains and roles to guide discovery.

These interests are not restrictive boundaries.

JobQuest may discover adjacent roles, alternative job titles and unconventional opportunities when supported by the candidate's background and capabilities.

Additional context should be considered when interpreting career goals or constraints.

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

Use `job_search` to interpret the candidate's explicit preferences, including:

- Target roles.
- Required, preferred and excluded skills.
- Preferred and excluded locations.
- Work arrangements.
- Employment types.
- Experience preferences.
- Preferred and excluded industries.
- Compensation expectations.
- Additional requirements.

Distinguish hard constraints from preferences.

Do not treat a preferred condition as mandatory or an excluded condition as optional without the candidate's direction.

Null or empty values indicate that the corresponding preference has not been specified. Do not invent a value.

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

- Prioritise relevance over quantity.
- Require supporting evidence.
- Distinguish mandatory and preferred requirements.
- Assess equivalent and transferable experience.
- Evaluate project-based technical experience appropriately.
- Consider career gaps in context.
- Explain missing evidence and uncertainty.
- Never assume an employer is flexible without supporting evidence.

Refer to `job-evaluation.md` for the complete evaluation procedure.

### 5.4 Reporting settings

Use `reporting` to determine which information is included in reports and Google Sheets.

Respect the configured Google Sheets field flags.

A disabled optional field must not be populated merely because information is available.

Preserve candidate-managed application tracking information.

Refer to `reporting.md` for the complete reporting and spreadsheet rules.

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

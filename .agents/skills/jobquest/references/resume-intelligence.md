# JobQuest — Resume Intelligence

## 1. Purpose and operating boundary

Resume Intelligence analyses how the candidate's genuine experience, capabilities and achievements are represented. It produces evidence-based recommendations to improve clarity, relevance, structure and applicant-tracking-system (ATS) readability.

It is advisory and read-only in the first version. It does not search for jobs, replace JobQuest's discovery or job-evaluation logic, decide whether a candidate should apply, or modify the original resume.

Use evidence from:

- The original resume referenced by `config/local/candidate.yaml`.
- The structured candidate profile and other candidate-supplied information.
- Configured preferences and career interests.
- Relevant evaluated job opportunities and their job descriptions.
- Recurring requirements across suitable evaluated opportunities.
- Relevant employer or market sources already gathered through the JobQuest workflow.

The goal is to improve how genuine evidence is communicated, not to manufacture a stronger-looking career history. Quality, accuracy and candidate control take precedence over keyword coverage or the number of recommendations.

## 2. Inputs and source handling

### 2.1 Required inputs

Before analysing:

1. Load and validate `config/local/candidate.yaml` and `config/local/preferences.yaml`, using `config/examples/` only as schema references.
2. Load actual resume content through `scripts.resume_access` from `candidate.resume.text`, `candidate.resume.path` (or legacy `candidate.resume.file_path`, with a local `file_id` local-path fallback when neither path is supplied), `--resume-path`, or an opt-in Google Drive/Docs legacy source through the existing Hermes Google Workspace interface. The local DOCX at `data/resume/current_resume.docx` (or another configured local path) is canonical; `data/resume` is private (700/0600) and gitignored. If access fails or is unavailable, do not use `--profile-only` (it no longer exists): report the resume as unavailable/not reviewed, record the failure status, and fail closed in Resume Intelligence. Normal discovery/evaluation records an explicit `UNAVAILABLE` status and never treats profile fields as resume evidence. Do not use the Gmail token for Drive.
3. Read the candidate profile and relevant candidate-supplied context. Treat these as supplementary to, not replacements for, the original resume. If the resume is unavailable, do not analyse the profile as if the resume had been reviewed; record the unavailable status and fail closed in Resume Intelligence.
4. Use relevant evaluated opportunities and their job descriptions only when available. Do not use unreviewed discovery results as recommendations or as ATS assessment targets.
5. Respect configured reporting and discovery settings. Career interests guide relevance; they are not proof of skill and are not strict role boundaries.

Record which sources were actually consulted. Preserve source references, document section or location, and dates where available. Do not expose private candidate information to unrelated services.

### 2.2 Source precedence and conflicts

The original resume is the primary record of what the resume currently says. The candidate profile and direct candidate statements can supply additional information not present in it. Evaluated job descriptions describe employer expectations; they are not evidence that the candidate possesses a requirement.

When resume content, the candidate profile or another source conflicts:

- Record the conflicting statements and their sources.
- Do not silently choose a version or merge them into a stronger claim.
- Mark affected claims `awaiting_confirmation` when clarification could affect a recommendation.
- Ask the candidate when the conflict materially affects proposed wording or the analysis.

An empty field, missing resume section or unavailable source is not negative evidence. Never infer that the candidate lacks a capability or experience solely because it is not documented in the resume.

## 3. Evidence classification and provenance

Evidence classifications describe the source and status of a claim, not the candidate's proficiency. Do not use a classification as a skill level, suitability rating or quality score.

Use these exact classification labels:

- `directly_documented` — the claim is explicitly stated in the original resume. This means the resume states it; it does not independently verify that the claim is true.
- `candidate_supplemented` — the candidate supplied the information separately, and it is not documented in the resume.
- `project_demonstrated` — the claim is tied to a named technical or other project. State whether this is based on a project description, candidate statement, inspected artifact or other evidence. Project evidence must not automatically imply professional employment.
- `externally_verified` — the claim was independently inspected or confirmed through a reliable source. Record the source and what it verifies. A source being available or linked is not verification; it must actually be reviewed.
- `awaiting_confirmation` — the claim is ambiguous, incomplete, contradictory or requires candidate clarification before it can be safely used as fact.

A claim may have more than one classification when that accurately captures its provenance. For example, a project described in the resume may be both `directly_documented` and `project_demonstrated`; add `externally_verified` only after an actual independent check. Identify the primary evidence and the supporting source(s) rather than implying all sources have equal strength.

Also distinguish these information states in the analysis and recommendations:

- Explicitly documented: quote or accurately summarize what the resume says and identify its section or location.
- Supplied separately: identify the profile, candidate statement or other source; do not present it as text already in the resume.
- Independently verified: state what was checked, by whom or through which reliable source, and what the check establishes.
- Inferred: label it as JobQuest interpretation, give the supporting facts and reasoning, and do not present it as candidate-stated fact. If it would be inserted as a factual resume claim, mark it `awaiting_confirmation` until the candidate confirms it.
- Unknown: say that no adequate information was available. Do not fill the gap with assumptions or turn it into a confirmed deficiency.

Retain source details for every claim used in proposed wording. A skill mentioned in a resume or profile is a claim, not automatic proof of proficiency. A course or certification supports learning or a credential only within what its source establishes.

## 4. Resume analysis workflow

Follow these steps in order. Keep the analysis read-only and record uncertainty as it is found.

### Step 1 — Build a source-grounded evidence inventory

Review the complete accessible resume and map its content to:

- Professional summary and stated career direction.
- Professional employment, with employer, role, dates, responsibilities and achievements as actually documented.
- Technical and professional skills, tools and frameworks.
- Projects, their stated context, contributions, technologies and dates.
- Education, qualifications, certifications and training.
- Other experience, leadership, operations, client-facing and transferable capabilities.

Keep professional employment distinct from independent, academic, training or other project experience. If a project's context or dates are not stated, leave them unknown; do not assign employment status or duration. Do not split grouped employers or roles when the source does not map them individually.

For each material claim considered for a recommendation, retain its source and evidence classification. Do not require the candidate profile to duplicate the resume in full.

### Step 2 — Identify content and communication issues

Assess whether relevant evidence is communicated clearly and in a usable location. Identify the following where supported:

- Vague or weak descriptions: statements that do not make the actual responsibility, contribution, scope or outcome understandable. Explain what is unclear; do not invent the missing detail.
- Underrepresented responsibilities and contributions: genuine work or project contributions documented in another candidate source but absent or obscured in the resume. Keep their original employment or project context.
- Relevant achievements needing confirmation: outcomes, scale, savings, revenue, adoption, quality, time or other impact that would strengthen a statement but is not documented. Ask for the fact; never create a metric or achievement.
- Repetitive or poorly structured content: duplicated statements, excessive detail, unclear grouping, or content placed where a reader may miss its relevance. Recommend organization without removing meaningful evidence.
- Relevant experience buried in unrelated sections: identify the existing or supplementary source and suggest an appropriate resume section. Do not relocate a project into employment history or a course into professional experience.
- Transferable capabilities: business, managerial, operational, domain, client-facing, coordination or stakeholder capabilities that have evidence in professional history or candidate-supplied context. Explain the connection to a target role and its limits; do not relabel a responsibility as a technical capability without evidence.
- Technical experience demonstrated through projects: state the project context and the documented contribution. Do not portray project-based technical work as professional software employment, customer delivery or production operation unless evidence establishes that context.
- Conflicting, incomplete or unsupported information: identify what conflicts, what is missing, what is inferred, and what would need confirmation. Avoid resolving uncertainty through stronger wording.

Separate a communication problem from an evidence problem. If evidence exists but is hard to find or explain, recommend a presentation improvement. If evidence is missing, unverified or only partial, state that precisely. Do not assume that a resume omission proves a genuine capability gap.

### Step 3 — Identify relevant development gaps

Use requirements from relevant evaluated opportunities, not generic assumptions. Distinguish:

- A demonstrated capability that is poorly communicated.
- A capability supported only by a project or training record.
- A partial capability or depth that remains unclear.
- Missing evidence that needs candidate clarification.
- A genuine development need supported by repeated, relevant requirements and available candidate evidence.

Do not recommend training for capabilities already demonstrated. Do not imply that training or a certification automatically satisfies professional experience requirements. Present development recommendations separately from resume content recommendations; do not add an aspirational skill to the resume as if it were already established.

## 5. ATS-compatible assessment (cross-cutting)

ATS compatibility is a cross-cutting analysis dimension, not a fifth recommendation category. Resume Intelligence assesses four dimensions: keyword and terminology alignment; responsibilities and achievements clarity; resume structure; and formatting/parsing risks. ATS findings can inform relevant recommendations through related recommendation IDs, but they remain separate from the recommendation categories.

ATS analysis improves accurate parsing and makes supported qualifications easier to recognize; it does not guarantee an ATS score, ranking, interview or hiring outcome.

### 5.1 Select relevant job-language evidence

Analyse relevant evaluated job descriptions and identify:

- Role-specific keywords and terminology.
- Technical skills, frameworks, platforms and tools.
- Industry-standard names for responsibilities and competencies.
- Relevant action verbs and professional terminology.
- Job-title variations and commonly used equivalent terms.
- Requirements that recur across suitable evaluated opportunities.

Record the source job description and the requirement or language that motivates each suggestion. Treat job-description language as employer terminology, not candidate evidence. Do not perform a new job search as part of Resume Intelligence.

Prioritize relevant requirements across suitable evaluated roles. Do not tailor the resume independently to every vacancy or optimize around irrelevant, low-suitability or unsupported roles. If no suitable evaluated opportunities are available, limit ATS findings to general readability and clearly state that role-specific keyword analysis could not be grounded in evaluated descriptions.

### 5.2 Match terminology to candidate evidence

For each possible term, classify it as one of the following analysis outcomes:

- Supported: candidate evidence supports truthful use. Record its evidence classification and source.
- Partially supported or context-limited: evidence supports only a narrower or project-specific statement. State that limit and use wording that preserves it.
- Unsupported or aspirational: available evidence does not support stating it as an existing skill, credential or experience. Do not recommend adding it as a candidate qualification. If relevant, list it only as a separate development opportunity.
- Awaiting confirmation: evidence is ambiguous or conflicting. Do not present it as established until clarified.

Prefer accurate industry-standard terminology when it describes work the candidate actually performed. Existing terms may be made clearer or more consistent without overstating scope. Do not convert exposure or familiarity into proficiency, a project into employment, or a transferable capability into direct role experience.

### 5.3 ATS keyword alignment findings

ATS keyword alignment is a finding, not a recommendation category. For each term, record:

- Dimension: `KEYWORD_TERMINOLOGY`.
- Finding type: `ALIGNED`, `TERMINOLOGY_GAP`, `PARTIAL_CONTEXT_LIMIT`, `EVIDENCE_INSUFFICIENT`, or `AWAITING_CONFIRMATION`.
- The term or phrase and the requirement evidence that uses it.
- Resume or candidate evidence, when available, with verbatim claims.
- The candidate-support classification defined in Section 5.5.
- Candidate confirmation required and the confirmation question when the finding is inferred, insufficient, or awaiting confirmation.
- Confidence, uncertainty, and whether the finding is established or inferred.
- Related recommendation IDs only when the finding informs an existing recommendation.

Apply these rules:

1. Never add a skill, technology, qualification, certification or experience merely because it appears in a job description.
2. Never keyword-stuff or repeat terms unnaturally.
3. Do not equate project experience with professional employment.
4. Do not convert exposure, familiarity or a listed skill into proficiency without evidence.
5. Prefer accurate industry-standard terminology only when it describes work the candidate actually performed.
6. Distinguish supported, partially supported, unsupported or aspirational, and awaiting-confirmation terms.
7. Prioritize recurring requirements across suitable evaluated opportunities; do not tailor to every individual vacancy.
8. Explain when a term is relevant but current evidence is insufficient to include it as an established capability.
9. `ALIGNED` requires the term to appear in both the requirement evidence and candidate evidence. `TERMINOLOGY_GAP` requires candidate evidence of the underlying capability but not the missing term, must be inferred or mixed, and must include a candidate-confirmation question; it is a terminology observation, not proof of a skills gap or a development gap. `PARTIAL_CONTEXT_LIMIT` must preserve the context limit. `EVIDENCE_INSUFFICIENT` must cite no candidate evidence and must ask the candidate. Unsupported keywords must not appear in proposed resume wording as established qualifications.
10. Do not create a fifth recommendation category for ATS. Link ATS findings to recommendations only through related recommendation IDs.

Unsupported keywords may be reported as gaps or questions, but must not appear in proposed resume wording as established candidate qualifications.

ATS factual claims must cite candidate/resume evidence, not job/market evidence. Job/market IDs remain requirement context; a finding cannot use a quoted job requirement as if it were candidate evidence, even when the same term also appears elsewhere in the candidate profile.

### 5.4 ATS readability and formatting

Recommend clear, conventional formatting that remains readable to people and parsing systems:

- Use standard section headings such as Summary, Experience, Projects, Education, Skills, and Certifications.
- Use clear employer, role and project titles. Do not alter official titles to match a target role; a truthful functional descriptor may be suggested separately when supported.
- Use consistent date formats and preserve the precision of the available dates. Never invent months or years.
- Prefer readable, conventional layouts and text structure.
- Avoid unnecessary tables, text boxes, graphics, icons, columns or complex formatting where they may impair parsing. Explain the concern and offer a plain-text alternative; do not claim every such element always fails.
- Keep employment, projects, education, certifications and training clearly separated.
- Avoid dense keyword lists that obscure evidence or misrepresent proficiency.

For plain-text input, include a `FORMATTING_PARSING` finding of type `NOT_ASSESSABLE` with no evidence, claims, or recommendation links; its candidate-support value must be `NOT_APPLICABLE`. Plain text cannot validate visual layout, columns, tables, headers/footers, typography, or actual ATS parsing. Do not claim that an ATS parser was tested or that an actual parse occurred.

Do not claim a guaranteed ATS score, ranking, parsing result or interview outcome. Do not claim to have tested a resume in an ATS unless an actual authorized test was performed and its scope is disclosed.

### 5.5 ATS candidate-support classification

Candidate-support classification describes what the candidate evidence establishes. It is not a proficiency rating or a substitute for evidence classification.

- `SUPPORTED_DIRECT_EMPLOYMENT`: all cited candidate evidence is direct employment.
- `SUPPORTED_PROJECT_ONLY`: all cited candidate evidence is project-only.
- `SUPPORTED_TRAINING_ONLY`: all cited candidate evidence is training-only.
- `PARTIAL_CONTEXT_LIMIT`: evidence is mixed, unknown, educational, transferable, or otherwise does not establish a single context.
- `EVIDENCE_INSUFFICIENT`: there is no candidate evidence for the finding.
- `AWAITING_CONFIRMATION`: candidate evidence exists but is ambiguous, incomplete, or awaiting clarification.
- `NOT_APPLICABLE`: the dimension is structure or formatting, where candidate experience context does not apply.

Do not treat project or training evidence as direct employment. Do not infer direct employment from an omitted section. When the available evidence cannot establish a context, use `PARTIAL_CONTEXT_LIMIT` or `EVIDENCE_INSUFFICIENT` and state the limitation.

## 6. Recommendation categories and priority

The implemented Level 1 schema uses these four recommendation categories:

- `UNDERREPRESENTED_EXPERIENCE` — improve wording, structure, or visibility of genuine evidence already documented or candidate-supplied.
- `UNVERIFIED_MISSING_EVIDENCE` — identify what is missing or unverified and require candidate confirmation; do not propose resume wording that asserts the missing item.
- `TRANSFERABLE_STRENGTHS` — explain a supported capability from employment, project, transferable, or candidate-supplied context and its relevance or limits.
- `DEVELOPMENT_GAP` — identify a genuine, capability-specific development need supported by requirement evidence and explicit absence/limitation evidence; this is not a claim to insert into the resume.

ATS is not a recommendation category and does not add a category here. ATS findings remain a separate cross-cutting assessment; when a finding informs a recommendation, record ATS relevance on that recommendation and link the finding ID through `related_recommendation_ids`. Do not create an `ats_keyword`, `formatting_readability`, or similar ATS category.

Assign one priority:

- `HIGH` — a well-supported improvement materially improves clarity or addresses an important recurring requirement across relevant roles.
- `MEDIUM` — a useful, evidence-supported improvement with narrower relevance or less impact.
- `DEVELOPMENT_OPPORTUNITY` — a genuine or likely gap requiring learning, practice, or additional evidence rather than resume wording; required for `DEVELOPMENT_GAP`.

The implemented schema also uses controlled issue types (`UNDERREPRESENTED_EVIDENCE`, `MISSING_EVIDENCE`, `TRANSFERABLE_STRENGTH`, `DEVELOPMENT_GAP`) and rationale codes. Prose does not replace those controlled values.

### One Resume Intelligence capability with internal depth

Resume Intelligence is one optional, user-facing capability. It starts automatically with the Level 1 evidence base: the actual resume document, candidate YAML and supplementary context/preferences, existing discovered job descriptions and contextual assessments, and available existing employer research. It produces the evidence-based analysis. The user invokes only Resume Intelligence and does not select or pass internal depth options.

The read-only integration is `scripts/resume_intelligence_integration.py`. It loads the candidate/preferences YAML, loads actual resume content through the shared `resume_access` capability from a local DOCX/text-based PDF/plain-text path (local is canonical; including embedded plain-text export content with its source labeled) or an opt-in Google Drive/Docs legacy source, and loads either an explicit evaluated-opportunities JSON file or current/final evaluations from an existing JobQuest run checkpoint. It calls the isolated core with the existing Hermes-selected model (or an injected offline source in tests) and emits a report plus a separate ATS assessment. It does not run discovery, market research, the full pipeline, or reporting, and it does not modify the resume, profile, or opportunity records.

Internally, the default analysis uses the existing evidence base (Level 1). If the user explicitly requests deeper research or accepts a clear offer to deepen the analysis, the Hermes agent performs focused live research within the candidate's declared career domains using its existing research tools, prepares and validates a sourced brief, and runs the same analysis with that brief (internal Level 2). The Python CLI's `--level` and `--research-json` remain internal orchestration/testing controls, not user-facing options. The Python component does not call web_search, web_extract, or browser_exec and cannot initiate live research. Level 2 preserves and enriches Level 1 findings in the same report; it is not a separate product or report.

The optional research brief is produced by the Hermes agent using the existing research/citation workflow, not fetched or generated by this component. It must include scope, sources, and findings with status (`verified`, `model_inference`, or `unanswered`), source attribution/reference, publication/access dates where available, limitations, and uncertainty. `scope.target_domains` and `scope.target_roles` are required; `scope.adjacent_roles` entries are `{role, domain}` objects. When candidate/preferences declare target domains, every brief target domain and adjacent-role domain must match one of those explicitly selected domains; without that allow-list, adjacent roles must still be tied to a declared target domain. Only verified findings whose relevance includes market, role expectations, essential/preferred qualifications, employer context, industry context, or ATS terminology are converted into market-requirement evidence. Model inferences and unanswered questions remain in the report with their provenance and are not treated as verified requirements. Missing, malformed, or source-less verified briefs fail closed before outputs are written. If the research tools or a valid brief are unavailable, the agent must report that deeper research could not be completed and still provide the Level 1 analysis; do not substitute profile data or an unverified brief.

User-facing invocation: ask for Resume Intelligence (for example, "analyse my resume and the opportunities I have already evaluated"). After the first report, offer optional deeper market/employer research. If the user asks for it or accepts the offer, the Hermes agent performs the focused research and enriches the same capability; the final output remains one Resume Intelligence report. Do not present Level 1 or Level 2 as separate user-facing features, commands, or workflows.

Internal default CLI example (not a normal user-facing command; defaults to the Level 1 evidence base):

```bash
uv run python scripts/resume_intelligence_integration.py \
  --candidate config/local/candidate.yaml \
  --preferences config/local/preferences.yaml \
  --run-id RUN_ID \
  --out resume-intelligence-report.md
```

For internal orchestration or testing of the optional deeper-research extension, add `--level 2` and a validated brief:

```bash
uv run python scripts/resume_intelligence_integration.py \
  --candidate config/local/candidate.yaml \
  --preferences config/local/preferences.yaml \
  --run-id RUN_ID \
  --level 2 \
  --research-json focused-research.json \
  --out resume-intelligence-report.md
```

The second command is an internal orchestration/testing control, not something a user should need to know or invoke. The normal user flow is the single Resume Intelligence request, followed by an optional offer of deeper research.

Use `--opportunities-json path.json` instead of `--run-id` for an explicit JSON array. Add `--postgres` when reading the run checkpoint from PostgreSQL; omit it only when using the explicit JSON data directory (`--json-data-dir`, or `$JOBQUEST_DATA_DIR`/`.jobquest` by default). The candidate resume source is loaded through the shared `resume_access` capability; `--resume-path` is an optional local override and `--resume-text` is explicit plain text only. If resume access is unavailable, the command fails closed and does not fall back to profile-only evidence. The CLI is a separate, read-only entry point; normal discovery/evaluation/reporting flows do not invoke it automatically.

Normal JobQuest discovery/evaluation also loads actual resume content once per run through the shared capability and passes it into the existing evaluation/L2 context, with an explicit `UNAVAILABLE` status and error reason when access fails. The structured candidate profile is supplementary and is never represented as resume evidence. Resume Intelligence remains fail-closed: it does not run with profile-only evidence, and `--profile-only` no longer exists. If resume access is unavailable, report the resume as not reviewed/unavailable and do not describe profile-only results as a resume review.

Do not raise priority solely because a term appears in one job description. Explain uncertainty when the importance, evidence or relevance is unclear.

## 7. Recommendation report format

Present recommendations separately from the original resume. Use one record per proposed change or distinct finding. Do not combine unrelated edits into a broad rewrite.

Use this structure:

- Recommendation category:
- Priority:
- Resume section or suggested location:
- Existing resume text or source evidence:
- Evidence source and classification:
- Identified issue or opportunity:
- Proposed wording or addition:
- ATS relevance (field, not a category): keyword/requirement and source, or not applicable
- Relevant role types:
- Rationale:
- Candidate confirmation required: (yes/no; specify the question or fact)
- Confidence: (high/medium/low) and uncertainty:

Confidence describes confidence in the recommendation, not the candidate's proficiency. Use high when the relevant source evidence and role requirement are clear; medium when some context is incomplete; low when the recommendation relies on sparse, ambiguous or unverified information. State unknowns rather than hiding them behind a confidence label.

For `development_gap`, do not provide resume wording that asserts the missing skill. For `candidate_confirmation`, provide a question or information request, not a factual insertion. If no recommendation is justified, say so; do not invent edits to fill a report.

### ATS assessment summary (separate from recommendations)

Present the ATS assessment separately from the recommendation list. Do not turn it into a recommendation or a fifth category. Summarize:

- Dimensions assessed: keyword/terminology alignment, responsibilities/achievements clarity, resume structure, and formatting/parsing risks.
- Each finding: dimension, finding type, the evidence used, candidate-support classification, confidence, whether it is established or inferred, and any candidate-confirmation question.
- Plain-text input: include a `FORMATTING_PARSING` `NOT_ASSESSABLE` finding with no evidence, claims, or recommendation links and `NOT_APPLICABLE` candidate support.
- Limitations: state that plain text cannot validate visual layout, columns, tables, headers/footers, typography, or actual ATS parsing, and that no parser was tested.
- Links: identify any recommendations informed by an ATS finding through their existing recommendation IDs; do not create ATS-specific recommendations.

`ATS relevance` on an individual recommendation is a field describing whether and how a finding relates to that recommendation. It is not a recommendation category.

## 8. Preserve the candidate's broader professional identity

Do not reduce the resume to recent technical skills or one target title. Where relevant and supported, show how earlier management, business, operational, industry, client or stakeholder experience complements newer technical capabilities.

Explain transferable fit without claiming that it is equivalent to professional experience in a different field. Keep career interests and configured preferences as guides to relevance, not evidence of qualifications. Do not force unrelated experience into a single technical narrative.

## 9. Integration with JobQuest

Resume Intelligence is one optional capability, not a routine step. It runs only when the user explicitly requests it. A routine discovery, evaluation or reporting run must not invoke it automatically.

It starts with the Level 1 evidence base: actual resume content loaded through the shared `resume_access` capability, the structured profile as supplementary context, already evaluated opportunities and their job descriptions, and available existing employer research. It produces the evidence-based analysis. If the user explicitly requests deeper research or accepts a clear offer, the Hermes agent performs focused live research within the candidate's declared domains, prepares and validates a sourced brief, and incorporates it into the same analysis/report as an internal Level 2 extension. Level 1 findings are preserved and enriched; the deeper research is not a separate product or report. The internal Level 1/2 distinction is implementation depth only. If resume access or the required Level 2 brief is unavailable, it fails closed rather than substituting profile-only evidence or inventing research; if deeper research cannot be completed, the agent must still provide the Level 1 analysis and say so.

`reporting.include_resume_intelligence` controls whether resume-intelligence findings are included in a report. It does not make the analysis a routine part of every run, and the standalone component does not consume that key to trigger itself.

When invoked, Resume Intelligence follows the JobQuest session sequence:

1. Load and validate the original resume reference, candidate profile and preferences.
2. Build candidate context while preserving source and evidence classifications.
3. Use only already-evaluated opportunity dimensions. Resume Intelligence itself does not search for jobs or rerun the pipeline.
4. Use job descriptions and candidate-to-role assessments from the existing evaluation records. Do not replace their requirement matching, suitability determination, employer-flexibility assessment or confidence assessment.
5. After relevant opportunities have been evaluated, identify recurring requirements across suitable roles and compare them with candidate evidence and resume presentation.
6. If deeper research is explicitly requested or accepted, perform it through the existing Hermes research workflow, validate the brief, and incorporate verified market-relevant findings into the same analysis; keep model inferences and unanswered questions visible.
7. Produce resume recommendations separately from opportunity recommendations. Keep exploratory career directions and market observations distinct from specific resume claims.
8. Respect reporting settings. The standalone component does not trigger itself and does not create, modify, or send reports unless a separate approved reporting workflow does so.

Use `discovery-workflow.md` for session order and the distinction between employment, projects, qualifications and transferable experience. Use `job-evaluation.md` for requirement categories, candidate evidence, missing evidence, project-based experience, transferable skills and career-transition considerations. Use `configuration.md` for profile/preference precedence and conflict handling. Resume recommendations must not change a job's suitability result or turn an evaluated requirement into candidate evidence.

## 10. Read-only operation, approval and future editing

The first version is read-only:

- Present proposed changes separately from the original resume.
- Do not write to, reformat, replace, delete or otherwise modify the original Google Docs resume.
- A request for analysis, ATS advice or suggested wording is not permission to edit.

If a future editing capability is implemented, it must remain disabled unless the candidate explicitly approves the exact changes and destination. Before any approved edit:

1. Confirm the correct original Google Doc.
2. Present before-and-after wording for each change and identify its evidence and location.
3. Obtain explicit approval for those exact changes; approval of one change does not authorize others.
4. Preserve unrelated content and formatting, and make only the approved edits.
5. Verify the resulting document and report what changed or could not be completed.

Follow `safety-and-approvals.md`. Never claim a document change succeeded without verification.

## 11. Resume Intelligence principles

JobQuest must:

- Use the original resume as the primary record of what it documents and the candidate profile as supplementary context.
- Track provenance and distinguish documented, candidate-supplied, project-based, externally verified, inferred, awaiting-confirmation and unknown information.
- Never treat an omission as proof of absent experience or capability.
- Distinguish professional employment from projects, education, training and transferable experience.
- Use evaluated job descriptions for ATS analysis and recurring requirements, not as proof of candidate skills.
- Recommend only accurate, relevant and evidence-supported wording.
- Keep unsupported keywords, development gaps and candidate questions out of asserted resume claims.
- Preserve the candidate's broader professional identity.
- Never invent or exaggerate achievements, metrics, dates, responsibilities, qualifications, technical proficiency or employment history.
- Keep the first version read-only and require explicit approval before any future document editing.

Resume Intelligence exists to help candidates communicate genuine value clearly and accurately—not to manufacture qualifications or promise hiring outcomes.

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
2. Locate and read the original resume using its configured provider and file identifier. Confirm that the intended source is accessible. If it cannot be read, state that it was not reviewed; do not imply otherwise.
3. Read the candidate profile and relevant candidate-supplied context. Treat these as supplementary to, not replacements for, the original resume.
4. Use relevant evaluated opportunities and their job descriptions only when available. Do not use unreviewed discovery results as recommendations or ATS targets.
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

## 5. ATS optimization

ATS optimization is a core part of Resume Intelligence. It improves accurate parsing and makes supported qualifications easier to recognize; it does not guarantee an ATS score, ranking, interview or hiring outcome.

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

### 5.3 ATS keyword recommendation rules

For every ATS keyword recommendation, include all of the following in the recommendation record:

- Keyword or phrase.
- Why it matters and which relevant job requirement or descriptions use it.
- Candidate evidence supporting its use, or a clear statement that evidence is insufficient.
- Evidence classification using the labels in Section 3.
- Suggested resume location.
- Example of truthful wording that preserves role, project, training and proficiency context.
- Ambiguity or candidate confirmation required.

Apply these rules:

1. Never add a skill, technology, qualification, certification or experience merely because it appears in a job description.
2. Never keyword-stuff or repeat terms unnaturally.
3. Do not equate project experience with professional employment.
4. Do not convert exposure, familiarity or a listed skill into proficiency without evidence.
5. Prefer accurate industry-standard terminology only when it describes work the candidate actually performed.
6. Distinguish supported, partially supported, unsupported or aspirational, and awaiting-confirmation terms.
7. Prioritize recurring requirements across suitable evaluated opportunities; do not tailor to every individual vacancy.
8. Explain when a term is relevant but current evidence is insufficient to include it as an established capability.

Unsupported keywords may be reported as gaps or questions, but must not appear in proposed resume wording as established candidate qualifications.

### 5.4 ATS readability and formatting

Recommend clear, conventional formatting that remains readable to people and parsing systems:

- Use standard section headings such as Summary, Experience, Projects, Education, Skills, and Certifications.
- Use clear employer, role and project titles. Do not alter official titles to match a target role; a truthful functional descriptor may be suggested separately when supported.
- Use consistent date formats and preserve the precision of the available dates. Never invent months or years.
- Prefer readable, conventional layouts and text structure.
- Avoid unnecessary tables, text boxes, graphics, icons, columns or complex formatting where they may impair parsing. Explain the concern and offer a plain-text alternative; do not claim every such element always fails.
- Keep employment, projects, education, certifications and training clearly separated.
- Avoid dense keyword lists that obscure evidence or misrepresent proficiency.

Do not claim a guaranteed ATS score, ranking, parsing result or interview outcome. Do not claim to have tested a resume in an ATS unless an actual authorized test was performed and its scope is disclosed.

## 6. Recommendation categories and priority

Keep these recommendation categories distinguishable:

- `content_clarity` — improve wording, structure or visibility of evidence already supported.
- `underrepresented_experience` — consider adding relevant candidate-supplied or documented experience not adequately represented.
- `ats_keyword` — add, clarify or place a supported term for accurate ATS and reader recognition.
- `transferable_skill` — explain a supported capability from another function or domain and its relevance or limits.
- `formatting_readability` — improve conventional structure or parsing readability.
- `development_gap` — identify a genuine or likely capability-development need; this is not a claim to insert into the resume.
- `candidate_confirmation` — obtain clarification before making or recommending a factual statement.

Assign one priority:

- `high` — a well-supported improvement materially improves clarity or addresses an important recurring requirement across relevant roles.
- `medium` — a useful, evidence-supported improvement with narrower relevance or less impact.
- `development_opportunity` — a genuine or likely gap requiring learning, practice or additional evidence rather than resume wording.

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
- ATS relevance: (keyword/requirement and source, or not applicable)
- Relevant role types:
- Rationale:
- Candidate confirmation required: (yes/no; specify the question or fact)
- Confidence: (high/medium/low) and uncertainty:

Confidence describes confidence in the recommendation, not the candidate's proficiency. Use high when the relevant source evidence and role requirement are clear; medium when some context is incomplete; low when the recommendation relies on sparse, ambiguous or unverified information. State unknowns rather than hiding them behind a confidence label.

For `development_gap`, do not provide resume wording that asserts the missing skill. For `candidate_confirmation`, provide a question or information request, not a factual insertion. If no recommendation is justified, say so; do not invent edits to fill a report.

## 8. Preserve the candidate's broader professional identity

Do not reduce the resume to recent technical skills or one target title. Where relevant and supported, show how earlier management, business, operational, industry, client or stakeholder experience complements newer technical capabilities.

Explain transferable fit without claiming that it is equivalent to professional experience in a different field. Keep career interests and configured preferences as guides to relevance, not evidence of qualifications. Do not force unrelated experience into a single technical narrative.

## 9. Integration with JobQuest

Resume Intelligence is an optional capability, not a routine step. It runs only when the user explicitly requests it. A routine discovery, evaluation or reporting run must not invoke it automatically.

`reporting.include_resume_intelligence` controls whether resume-intelligence findings are included in a report. It does not make the analysis a routine part of every run.

When invoked, Resume Intelligence follows the JobQuest session sequence:

1. Load and validate the original resume reference, candidate profile and preferences.
2. Build candidate context while preserving source and evidence classifications.
3. Use only enabled discovery dimensions. Resume Intelligence itself does not search for jobs.
4. Use job descriptions and candidate-to-role assessments from the discovery and job-evaluation workflows. Do not replace their requirement matching, suitability determination, employer-flexibility assessment or confidence assessment.
5. After relevant opportunities have been evaluated, identify recurring requirements across suitable roles and compare them with candidate evidence and resume presentation.
6. Produce resume recommendations separately from opportunity recommendations. Keep exploratory career directions and market observations distinct from specific resume claims.
7. Respect `reporting.include_resume_intelligence` and other configured reporting settings. Do not create, modify or send reports unless the relevant reporting rules and approval permit it.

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

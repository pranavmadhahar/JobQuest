# JobQuest Source Adapter Contracts

## 1. Purpose

This document defines the common contract between JobQuest's discovery workflow and its job-source adapters.

The purpose is to allow different job sources to be integrated through a consistent interface without coupling the adaptive search planner or discovery workflow to provider-specific APIs, Actors, response formats or authentication mechanisms.

Initial sources:

1. Jooble API
2. Adzuna API
3. Naukri Apify Actor
4. Indeed Apify Actor

This document defines interfaces and responsibilities. It does not authorise source execution, paid usage or unrestricted scraping.

## 2. Architectural boundaries

JobQuest separates source execution from discovery planning and opportunity evaluation.

| Component | Responsibility |
|---|---|
| Adaptive search planner | Creates initial and expansion search tasks |
| Source adapter | Executes source-specific searches and interprets provider responses |
| Normalisation layer | Converts adapter records into JobQuest's common opportunity structure |
| Discovery workflow | Coordinates tasks, measures coverage and yield, and decides whether to expand |
| Evaluation engine | Evaluates candidate suitability using job and candidate evidence |
| Hermes | Orchestrates the overall workflow |

An adapter must not independently decide which role families or search terms JobQuest should explore.

An adapter must not perform candidate suitability evaluation, employer research or shortlist ranking.

Provider-specific implementation details must remain inside the corresponding adapter.

## 3. Common adapter interface

Every source adapter must expose a consistent interface.

The conceptual interface is:

```python
# The current adapters expose module-level functions rather
# than a shared JobSourceAdapter class.

get_capabilities() -> dict
validate_task(task) -> validation_result
execute_task(task) -> dict
```

The REST adapters (Jooble and Adzuna) execute requests through execute_task. The Apify adapters (Naukri and Indeed) expose execute_task to start an asynchronous Actor run and collect_run to check its status and retrieve results. The adapters share a common result envelope but do not implement a single object-oriented adapter class.

The methods have the following responsibilities.

### 3.1 get_capabilities

Returns the source's supported search capabilities and operational constraints.

Capabilities must describe:

- Query batching mode.
- Location batching mode.
- Pagination support.
- Supported continuation mechanism.
- Relevant request or execution constraints.
- Supported search parameters.
- Any source-specific restrictions.

Capability declarations must reflect verified source behaviour, not assumptions.

### 3.2 validate_task

Validates whether a planned task can be executed by the adapter.

Validation includes:

- Required search parameters.
- Query and location batching constraints.
- Supported pagination or continuation state.
- Source-specific request limits.
- Required configuration and credentials.
- Available permitted usage, where it can be established.

Reject an invalid or unsupported task before initiating source execution.

Return a clear validation error explaining the problem.

### 3.3 execute

Executes a validated search task and returns a structured adapter result.

The adapter is responsible for:

- Constructing provider-specific requests.
- Applying the required authentication.
- Executing the permitted search operation.
- Handling provider-specific response formats.
- Mapping provider records into the adapter's common record format.
- Returning pagination information where available.
- Reporting execution errors and usage information.

The adapter must not silently change the requested search parameters or expand the search independently.

## 4. Search task contract

The adaptive planner produces source-independent task definitions.

A task should contain the following information where applicable:

| Field | Description |
|---|---|
| `task_id` | Stable identifier for the planned task |
| `source_id` | Source adapter identifier |
| `role_family_id` | Associated candidate role family |
| `queries` | Search queries assigned to the task |
| `locations` | Locations assigned to the task |
| `action` | Search or continuation action |
| `page_token` | Provider continuation information, when applicable |
| `status` | Current execution status |
| `metadata` | Additional task context |

Example:

```json
{
  "task_id": "task_example_001",
  "source_id": "adzuna",
  "role_family_id": "business_development",
  "queries": ["Business Development Manager"],
  "locations": ["Delhi NCR"],
  "action": "search",
  "page_token": null,
  "status": "planned",
  "metadata": {}
}
```

The example is illustrative, not a required identifier or a live search request.

The adapter must use the task's assigned parameters and must not substitute unrelated candidate preferences or search terms.

## 5. Adapter result contract

Every successful adapter execution must return a consistent result structure.

Conceptually:

```json
{
  "task_id": "task_example_001",
  "source_id": "adzuna",
  "status": "completed",
  "records": [],
  "pagination": {
    "has_more": false,
    "next_page_token": null
  },
  "usage": {
    "requests": 1
  },
  "metadata": {},
  "error": null
}
```

This example illustrates the richer result envelope used by the REST adapters. The Apify adapters return the common fields task_id, source_id, status, records, metadata and usage, but do not currently return the same pagination object. Their usage request count represents HTTP requests made to the Apify API, not Actor compute units or monetary cost. Optional fields vary by adapter and execution outcome.

The fields are described below.

An adapter must preserve records successfully retrieved before a later request or page fails.

A failed execution may therefore contain partial records. When this happens:

- Keep all successfully retrieved records in `records`.
- Set `metadata.partial_results` to `true`.
- Include information about successfully completed pages or requests.
- Preserve the error details in `error`.

The workflow decides whether the task should be resumed or retried. Partial results must never be silently discarded.

### 5.1 Execution status

Use the common execution statuses:

- `completed` – The search or collection operation completed successfully.
- `running` – An asynchronous Apify Actor run is still active.
- `failed` – The operation failed or returned an unusable result.

The workflow maintains the broader task lifecycle, including planned. The Apify adapters may also return running while an Actor execution is in progress. The workflow must distinguish that state from a completed search.

A provider response containing no results may still represent a successfully completed search. Do not classify an empty result set as an execution failure.

### 5.2 Records

Return records using a consistent adapter-level structure.

Each record should preserve available information such as:

- Source identifier.
- Source job or requisition identifier.
- Job title.
- Employer name.
- Job description or source summary.
- Original posting URL.
- Location.
- Work arrangement.
- Employment type.
- Advertised experience.
- Skills and qualifications.
- Publication date.
- Source retrieval date.
- Original provider metadata needed for traceability.

Missing information must remain missing or explicitly unknown.

Do not fabricate values to make records appear complete.

The shared normalisation layer is responsible for converting these records into the final JobQuest opportunity structure.

### 5.3 Pagination

Pagination behaviour is source-specific:
- Jooble and Adzuna: Support adapter-level page continuation. Each execution retrieves one page. When more results are available, the adapter returns pagination.has_more and a numeric pagination.next_page_token. A subsequent task uses the continue action and the returned page_token.
- Naukri: Does not expose adapter-level continuation. Its Actor input includes maxPages, which controls pagination performed internally by the Actor.
- Indeed: Does not expose adapter-level continuation. The Actor processes the configured search terms and result limit.
The Apify adapters use asynchronous execution and separate collection. Actor status checks and dataset retrieval must not be described as page continuation.

The workflow must not assume that every source returns a pagination object.

### 5.4 Usage information

Report usage information where available.

Relevant measurements may include:

- Request count.
- Actor runs.
- Compute units.
- Execution duration.
- Data transfer.
- Estimated usage cost.
- Provider quota information.

Use `null` when a value is unavailable or cannot be established reliably.

Do not report an estimated cost as an actual charge.

The adapter must not initiate unapproved paid usage.

### 5.5 Metadata

Preserve useful provider metadata, including:

- Retrieval timestamp.
- Provider request identifier.
- Provider response status.
- Source-specific warnings.
- Relevant response diagnostics.

Avoid storing unnecessary personal information or credentials in task results.

## 6. Error contract

Adapters must distinguish execution errors from valid empty results.

Use clear error categories, including:

| Error category | Meaning |
|---|---|
| `configuration_error` | Missing or invalid adapter configuration |
| `authentication_error` | Authentication failed |
| `access_denied` | Provider refused access |
| `rate_limited` | Provider quota or rate limit reached |
| `resource_exhausted` | Permitted usage allowance exhausted |
| `invalid_request` | Search parameters rejected |
| `provider_error` | Provider returned an execution error |
| `network_error` | Connection or transport failure |
| `timeout` | Execution exceeded its permitted duration |
| `response_error` | Response could not be interpreted reliably |
| `unsupported_operation` | Requested capability is not supported |

An error result should preserve:

- Task identifier.
- Source identifier.
- Error category.
- Human-readable explanation.
- Retryability, when known.
- Provider status or diagnostic information, where available.
- Usage consumed, where known.

Do not automatically retry every error.

Retry decisions belong to the workflow and must respect provider restrictions, retry limits and resource safeguards.

Authentication failures, access restrictions and exhausted allowances must not trigger attempts to bypass the restriction.

### Error mapping across application layers

Adapters must report provider-neutral error categories using the common adapter error contract.

The Python engine is responsible for mapping adapter errors into stable engine/CLI error codes. The Hermes plugin must expose these engine-level codes without independently interpreting provider-specific errors.

For example, a provider rate-limit response should be mapped by the engine to a consistent quota-exceeded error, regardless of which job source produced it.

This keeps error handling consistent across adapters, the CLI and future integrations.

## 7. Source-specific capability declarations

The initial planner configuration declares the following capabilities.

These declarations are the current planning contract and must be verified against the actual provider interface before implementing or executing each adapter.

| Source       | Query mode       | Location mode | Adapter pagination | Execution         |
|--------------|------------------|---------------|--------------------|------------------|
| Jooble       | Single           | Single        | Yes                | Synchronous REST |
| Adzuna       | Single           | Single        | Yes                | Synchronous REST |
| Naukri Actor | Multiple         | Multiple      | No                 | Asynchronous Apify |
| Indeed Actor | Multiple (max 10)| Single        | No                 | Asynchronous Apify |

### 7.1 Jooble

Adapter identifier: `jooble`

The adapter must:

- Support one search term per request.
- Support one location per request.
- Use the appropriate country-specific API configuration and endpoint.
- Respect the applicable API request quota.
- Support pagination using the `page` parameter.
- Use `ResultOnPage` to control the requested page size.
- Execute one API request per planned task.
- Return provider job records in the common adapter format.
- Return pagination information, including `has_more` and the next page token.
- Report API errors, quota restrictions and partial results.

The planner and workflow decide whether to schedule subsequent pages. The adapter must not autonomously fetch all available pages.

### 7.2 Adzuna

Adapter identifier: `adzuna`

The adapter must:

- Support one search term per request.
- Support one location per request.
- Handle provider pagination and continuation.
- Preserve relevant job identifiers and source URLs.
- Report request failures, rate limits and usage information where available.

The adapter must use only permitted API access and respect the applicable account and usage restrictions.

Do not treat a temporary validation or trial allowance as a permanent free entitlement.

### 7.3 Naukri Apify Actor

Adapter identifier: `naukri`

The adapter must:

- Support multiple search terms and locations where the selected Actor permits.
- Translate JobQuest task parameters into the Actor's verified input schema.
- Handle Actor execution and result retrieval.
- Map Actor output into the common adapter record format.
- Report Actor execution status, usage and failures.
- Handle continuation only if the selected Actor exposes a supported mechanism.

Naukri accepts multiple search queries and multiple locations in one Actor input. The adapter configures Actor-side pagination through maxPages (default 5, maximum 50). This is not adapter-level page continuation. The adapter starts one asynchronous Actor run and exposes a separate collection operation. It does not automatically poll or retry the Actor run.

The current Actor input enables Apify Proxy. Confirm its applicable account costs and obtain approval before using or changing chargeable configurations.

### 7.4 Indeed Apify Actor

Adapter identifier: `indeed`

The adapter must:

- Support multiple search terms and locations where the selected Actor permits.
- Translate JobQuest task parameters into the Actor's verified input schema.
- Handle Actor execution and result retrieval.
- Map Actor output into the common adapter record format.
- Report Actor execution status, usage and failures.
- Handle continuation only if the selected Actor exposes a supported mechanism.

Indeed accepts multiple search queries (up to 10) but exactly one location per Actor run. The default results_wanted value is 20, with a maximum of 50 per search term. The adapter starts one asynchronous Actor run and exposes a separate collection operation. It does not provide adapter-level pagination, automatic polling or automatic retries. The Actor configuration declares internal retries; these should not be confused with retries performed by the JobQuest adapter.

The current Actor input enables Apify Proxy. Confirm its applicable account costs and obtain approval before using or changing chargeable configurations.

## 8. Normalisation and data integrity

Adapters must preserve the information returned by the provider and map it into the common adapter record format.

The shared normalisation layer must:

1. Convert source-specific records into a common JobQuest opportunity structure.
2. Standardise field names and compatible data types.
3. Preserve original source values where useful.
4. Preserve source identifiers and original URLs.
5. Distinguish missing, unavailable and unverified information.
6. Normalise dates without inventing publication dates.
7. Retain source provenance for duplicate resolution.
8. Avoid interpreting missing data as evidence that a requirement is absent.

Normalisation must not perform candidate suitability evaluation or remove potentially relevant opportunities.

## 9. Retry, idempotency and execution state

The discovery workflow owns retry decisions and task-state persistence.

Adapters must:

- Return results associated with the original task identifier.
- Avoid changing task identity.
- Avoid hidden or unbounded retry loops.
- Report partial execution or provider failures clearly.
- Preserve enough information for the workflow to determine whether a task can be safely retried.

Where a provider request may be repeated, the workflow should avoid unnecessary duplicate execution and preserve already retrieved records.

Do not assume that every provider supports idempotency keys.

## 10. Resource and access safeguards

Every adapter must comply with the JobQuest resource policy.

Requirements:

1. Use only the configured and permitted access method.
2. Respect provider quotas and account restrictions.
3. Do not silently upgrade to a paid plan.
4. Do not activate paid proxies or chargeable Actor options without approval.
5. Report usage when the provider exposes it.
6. Stop execution when a permitted resource allowance is exhausted.
7. Return clear errors when access is unavailable.
8. Do not bypass access controls, authentication or rate limits.
9. Do not claim that a source was searched when execution did not occur.

If an adapter cannot establish that an operation is permitted within the available resource allowance, it must not proceed with potentially chargeable execution.

Both Apify adapters configure useApifyProxy: true in their Actor input. Naukri and Indeed each have a local default daily Actor-run limit of one. These are JobQuest safeguards, not statements of the user's Apify account quota, Actor pricing or free-tier allowance. Naukri also configures limits for maximum jobs, pages and concurrency; Indeed configures limits for results per search term and total records.

The workflow must preserve pending tasks and report incomplete source coverage.

## 11. Configuration and credentials

Source configuration must be kept separate from candidate preferences and search-planner policy.

Use local configuration and environment-based secrets as appropriate.

Never:

- Commit API keys or Actor credentials.
- Include credentials in logs.
- Copy credentials into task metadata.
- Store secrets in example configuration files.
- Treat an example credential or configuration value as usable.

A source may be enabled in the planner configuration while its adapter remains unavailable because credentials or prerequisites have not been configured.

Report this as a source availability or configuration issue, not as a successful search.

## 12. Adding a new source

A future source must implement the common adapter contract.

Before enabling it, verify:

1. Permitted access method.
2. Authentication requirements.
3. Search capabilities.
4. Query and location batching behaviour.
5. Pagination and continuation support.
6. Rate limits and usage restrictions.
7. Cost and free-tier conditions.
8. Response structure and data quality.
9. Source URL reliability.
10. Error and retry behaviour.

Add its verified capabilities to the planner configuration.

Implement the adapter without changing the adaptive planner's source-independent task structure.

Add adapter-specific tests and update the discovery workflow only where genuinely new operational behaviour is required.

## 13. Contract acceptance criteria

An adapter is ready for integration when:

- It exposes the common interface.
- It declares verified capabilities.
- It validates incoming tasks.
- It returns the common result structure.
- It preserves source identifiers and provenance.
- It distinguishes empty results from failures.
- It handles pagination according to its declared capabilities.
- It reports usage and resource restrictions where available.
- It does not perform candidate evaluation or independent search expansion.
- It does not initiate unapproved paid usage.
- Its behaviour is covered by tests using fixtures or controlled test responses.

No adapter should be considered production-ready solely because it can return a list of job records.

Each adapter execution processes one provider request or one provider-defined execution unit.

For paginated REST APIs, the adapter processes one page per task and returns pagination metadata, including `has_more` and an opaque continuation token.

The workflow and planner decide whether to schedule the next page. The adapter must not automatically fetch all available pages.

Provider-specific pagination details remain inside the adapter. The planner and workflow use the common continuation contract.

Some providers, such as Apify Actors, may handle pagination internally during a single Actor run. Their adapters must represent this provider-specific behaviour accurately.

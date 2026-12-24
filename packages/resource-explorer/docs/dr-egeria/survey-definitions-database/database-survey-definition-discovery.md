## Create Governance Action Process Step
### Display Name
Database Discovery — Db Derived

### Qualified Name
GovActionProcessStep::DatabaseDiscoverySurvey::db_derived

### Description
Zero-fetch derivation over already-stored rows.

### Produced Guards
survey-completed, survey-invalid, survey-failed, Any

### Ignore Multiple Triggers
true

### Additional Properties
| Parameter Name | Parameter Value |
|---|---|
| executes_at | resource-explorer |
| supported_technology_type | PostgreSQL Database |
| re_analysis_step | db_derived |

___

## Create Governance Action Process
### Display Name
Database Discovery

### Qualified Name
GovActionProcess::DatabaseDiscoverySurvey

### Description
A first picture of a database, worked out from results already stored. It covers what kind of database it is, how its tables relate, what one row stands for, its shape as a fingerprint, its subjects, the time and places it covers, and its hub tables (db_derived). It opens no connection to the database: it reads the stored results of the Database Scouting Scan, so run that first. The same step also refreshes the derived analyses of the Analysis stage. SQL analysis is not part of it (owner decision 2026-10-16: it re-runs the whole default survey).

### Additional Properties
| Parameter Name | Parameter Value |
|---|---|
| supported_technology_type | PostgreSQL Database |
| survey_kind | discovery |

___

## Link First Process Step
### Governance Action Process
GovActionProcess::DatabaseDiscoverySurvey

### Governance Action Process Step
GovActionProcessStep::DatabaseDiscoverySurvey::db_derived

___

## Link Action to Action Executor
### Governance Action Type
GovActionProcessStep::DatabaseDiscoverySurvey::db_derived

### Governance Engine
ResourceExplorerSurvey

### Request Type
re-db-derived

### Description
Egeria dispatches GovActionProcessStep::DatabaseDiscoverySurvey::db_derived to Resource Explorer's engine, which claims it and runs RE step db_derived.

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
Which resources overlap with this one — the same data, a subset, a stand-in or a replacement — and how does this one differ?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
What is the scope of the data in time — collection period, validity and coverage?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
What kind of database is this — transactional, analytical, reference data, staging or a copy?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
Is there a data model here — do the tables relate through foreign keys, or is this a bag of tables?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
What is the grain of each table — one row per what?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
Is this a copy, subset or superset of a resource we already know — structurally, by schema or file signature?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
Which tables would a consumer start with?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
What is this data about — which subjects, business terms or data classes does it appear to hold?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
What period and places does this appear to cover, from catalog statistics and names alone?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
Could this be in scope for what I am looking for — worth the full pass?

___

## Link Element To Scope
### Target Element
Database Discovery

### Scope Reference
How well-modelled is this database — keys, constraints, foreign-key coverage, orphan tables and grain clarity?


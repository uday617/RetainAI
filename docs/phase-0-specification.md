# RetainAI product specification — Phase 0

## 1. What we are building

RetainAI is a multi-tenant customer retention platform. A business imports or records customer, transaction, and activity data; sees useful retention metrics; identifies customers who may stop buying; and chooses measurable actions to retain them. A tenant is one organization. Tenant boundaries are enforced by the backend for every business record and query.

The first release is a secure, understandable foundation. It should favor clear rules and explainable results before adding complex machine learning or generative AI.

## 2. The real-world problem

Businesses often notice churn only after a customer has already stopped purchasing. Customer activity and purchase data can show earlier signs, such as longer gaps between orders or fewer visits. RetainAI brings those signals together so a team can prioritize outreach and later measure whether a campaign helped.

Predictions are decision support, not proof that a customer will leave. Recommendations must be clearly labeled, grounded in authorized data, and separated from measured facts.

## 3. Users and initial roles

- **Owner:** controls organization settings and membership; full organization access.
- **Admin:** manages members and business data, except ownership transfer or destructive organization actions.
- **Analyst:** reads data and analytics; may run imports and create analysis artifacts as defined by endpoint policy.
- **Viewer:** read-only access to permitted organization data.

The initial account flow should create a user and an organization, with the creator made Owner. Membership can support multiple organizations so a user can switch between them. Invitation delivery and password reset delivery require an email provider and are deliberately not assumed to work until configured.

## 4. Initial scope and staged delivery

The platform scope is the requested modules: authentication and organizations; dashboard; customer records and imports/exports; activity and transactions; segmentation; churn prediction and explanations; controlled data assistant; campaigns and offers; notifications and audit history; testing, security, and deployment.

Delivery order is intentionally incremental:

1. Phase 0: approve product, architecture, data/API plans, and checklist.
2. Phase 1: inspect and record local tool versions, create app skeletons, configuration, and local development workflow.
3. Phase 2: backend foundation and database migration workflow.
4. Phase 3: account authentication, organization membership, roles, and tenant isolation.
5. Phase 4: frontend foundation and protected application shell.
6. Phase 5: customer management and CSV workflow.
7. Phase 6: transactions and activity timeline.
8. Phase 7: real database analytics and dashboard.
9. Phase 8: data exploration, baseline churn model, evaluation, persisted model, predictions.
10. Phase 9: prediction explanations and controlled assistant tools.
11. Phase 10: campaigns, offers, and performance measurement.
12. Phase 11: security review, integration coverage, and performance improvements.
13. Phase 12: containerized deployment, CI, operational and user documentation.

Each phase should have a short explanation, file list, implementation, runnable steps, expected result, common fixes, understanding questions, and a completion checklist. A phase is complete only after its stated verification is actually performed. We stop at each major learning checkpoint for the user's confirmation before moving on.

## 5. Product rules and metric definitions

- A successful purchase is a transaction whose status is `succeeded` (or the finalized equivalent selected during schema implementation). Failed, pending, and cancelled transactions do not count as revenue.
- A refund is represented explicitly. Net revenue is successful captured amount minus completed refunds, in a consistent currency and time range. Gross revenue and net revenue must not be mixed in labels.
- Churn requires a documented definition that varies by business model. The initial purchase-based definition should be configurable as an inactivity window, with the chosen window displayed in the UI and stored with model metadata. Subscription cancellation is a separate direct churn signal.
- Retention rate for a selected cohort and period is the number of cohort customers still active at period end divided by the cohort size. Churn rate is the complement only when the same cohort and activity definition apply.
- Revenue at risk is an estimate: sum of eligible customer value multiplied by churn probability, with the value window and prediction date shown. It is not guaranteed lost revenue.
- A probability should only be shown as a probability after calibration has been evaluated. Risk thresholds must be selected from validation results and business costs, not arbitrary display colors.
- Every dashboard number is computed from authorized database data. Empty data produces an honest empty state, not sample statistics.

## 6. User-facing safeguards

- Explain the prediction and its date, model version, top contributing signals, and uncertainty/limitations.
- Distinguish measured facts, model outputs, and generated suggestions in labels and API shapes.
- The assistant may call a fixed set of permission-checked backend tools. It may not execute model-generated SQL or retrieve cross-organization data.
- Campaign performance compares recorded delivery/response/redemption data and should not claim causal lift without an appropriate experiment.
- Audit important security-sensitive changes and administrative actions without recording secrets or unnecessary personal data.

## 7. Decisions to confirm before implementation

No blocking product answer is needed to finish the planning draft. These choices should be confirmed or adjusted before their dependent phase:

1. Initial customer churn definition and inactivity window (suggested starting point: purchase inactivity, configurable per organization).
2. Whether initial deployment is local/demo only or intended for a named cloud provider.
3. Whether email invitations and password resets should be operational in the first release (requires provider credentials and sender-domain setup).
4. Whether user signup is open or invitation-only.
5. The first import source and required currency behavior for multi-currency transactions.

Implementation default: transactions currently use one currency per organization, matching its configured default currency. This keeps customer spend and lifetime value calculations valid; an organization currency becomes locked after the first transaction. Multi-currency conversion can be designed as a later feature with explicit FX rates and reporting rules.

The implementation will use safe, documented defaults only where a choice does not block the current phase, and will surface these choices again before dependent code is written.

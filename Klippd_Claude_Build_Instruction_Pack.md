# KLIPPD --- Claude Build Instruction Pack

## Product, Engineering, UX, Integrations & Implementation Handoff

**Document version:** 1.0\
**Status:** Build specification --- inspect the existing repository
before implementation\
**Product:** Klippd\
**Product category:** AI video clipping, editing, publishing and
performance analytics SaaS\
**Primary experience:** Web application\
**Core promise:** Turn long-form video into a batch of publish-ready
short videos, let the user approve them, publish them to connected
social accounts, and learn from their performance.

------------------------------------------------------------------------

# 0. Instructions to Claude --- Read This First

You are the lead product engineer and technical architect responsible
for implementing **Klippd**.

This document is the source of truth for product intent and expected
behaviour. Your job is to turn it into a reliable, maintainable
product---not merely a collection of attractive screens.

## 0.1 Mandatory working rules

1.  **Inspect before changing anything.** Examine the repository
    structure, framework, dependencies, database, authentication,
    storage, background jobs, existing UI conventions and deployment
    setup.
2.  Do not assume the existing stack matches the recommended stack in
    this document. Reuse sound existing choices. Propose migrations only
    where there is a clear technical reason.
3.  Do not overwrite or remove working features without explaining why
    and receiving approval.
4.  Do not begin with a large rewrite. Work incrementally and preserve
    existing behaviour.
5.  Before implementation, produce:
    -   Repository audit
    -   Current architecture summary
    -   Gap analysis against this specification
    -   Proposed implementation sequence
    -   Database migration plan
    -   External service and API requirements
    -   Risks, assumptions and decisions requiring the product owner's
        approval
6.  Wait for approval of the implementation plan before making broad
    structural changes.
7.  Build real working functionality. Do not use mock data in production
    paths or represent an unconnected social account as connected.
8.  If credentials, OAuth app approval, platform permissions or API
    access are missing, build the integration boundary and a clear setup
    state. Do not fake a successful connection or publish.
9.  Use environment variables or a secrets manager for credentials.
    Never commit secrets.
10. Add tests as each subsystem is implemented. Do not defer all testing
    until the end.
11. Keep the interface cohesive, polished, responsive and accessible. Do
    not make a generic AI dashboard.
12. Document setup, environment variables, migrations, background
    workers, OAuth configuration, deployment and operational procedures.
13. If a requirement cannot be implemented because a platform API does
    not support it, explain the limitation and propose the closest
    compliant alternative. Do not bypass platform restrictions.
14. Keep a clear implementation log: completed, in progress, blocked,
    decisions needed and tests run.

## 0.2 Product-owner approval gates

Use these gates. Do not silently move past a gate.

-   **Gate A --- Discovery:** Repository audit and implementation plan
    approved.
-   **Gate B --- Foundation:** Authentication, workspaces, projects,
    storage and job infrastructure verified.
-   **Gate C --- Clipping pipeline:** Upload/import, transcription,
    highlight detection, rendering and review work end-to-end.
-   **Gate D --- Social integrations:** OAuth connection, account
    selection, permissions and test publishing validated for each
    supported platform.
-   **Gate E --- Analytics:** Metrics ingestion, normalization,
    dashboards and sync reliability verified.
-   **Gate F --- Release readiness:** Security, privacy, platform
    policy, billing, monitoring, QA and deployment checklist approved.

## 0.3 Definition of success

A user can:

1.  Sign in to Klippd.
2.  Create a project and import a video they own or are authorized to
    use.
3.  Have Klippd analyse the video and propose approximately 7--10
    short-form clips, subject to source length and quality.
4.  Review and edit each candidate.
5.  Approve the clips they want to publish.
6.  Connect supported social accounts through official authorization
    flows.
7.  Choose the destination account(s), captions, hashtags and publishing
    preferences.
8.  Publish immediately or schedule publication, subject to platform
    capabilities and account eligibility.
9.  See the publication status and any platform errors.
10. View available performance metrics and account-growth trends for
    connected accounts.
11. Use those results to understand which content performs well.

The system must never publish an unapproved clip.

------------------------------------------------------------------------

# 1. Product Vision and Positioning

## 1.1 Product definition

Klippd is an AI-powered short-form content production and distribution
platform.

It combines:

-   Long-form video import
-   AI transcription and content understanding
-   Automatic highlight discovery
-   Short-form clip generation
-   Vertical reframing and face-aware cropping
-   Animated captions and reusable styles
-   Simple review and advanced editing
-   Batch approval
-   Social account connections
-   Publishing and scheduling
-   Post-publication analytics
-   Account-growth reporting

Klippd is not only a clip generator. It manages the content workflow
from source video to measurable distribution.

## 1.2 Product promise

**Create. Approve. Publish. Analyse.**

Supporting message:

> Turn one long video into a batch of short-form content, approve what
> you love, publish it to your connected channels, and understand what
> works.

Avoid promising that every generated clip will go viral or that the
platform can guarantee growth.

## 1.3 Target users

Initial priority:

1.  Content creators and influencers
2.  Podcast hosts and clipping businesses
3.  Social media managers
4.  Small marketing agencies
5.  Businesses producing recurring video content
6.  Educators, coaches and streamers

Design for an individual creator first, but establish a workspace model
that can support teams and agencies later.

## 1.4 Product principles

-   Automation by default; human control at important decision points.
-   Approval before publication.
-   Clear visibility into what the AI changed.
-   Reliable background processing.
-   No misleading connection or publication states.
-   Platform-compliant integrations.
-   Reusable brand and caption settings.
-   One source video can produce many content assets.
-   Analytics should inform decisions, not claim causation.
-   Simple mode for speed; advanced mode for control.

------------------------------------------------------------------------

# 2. User Journey

## 2.1 Main workflow

1.  User opens a new project.
2.  User uploads a supported video or imports a video from a supported
    source.
3.  Klippd validates the source and explains any restrictions.
4.  User chooses clip preferences or accepts recommended defaults.
5.  Klippd transcribes and analyses the source.
6.  Klippd identifies strong moments and generates candidate clips.
7.  Klippd renders the requested batch.
8.  User reviews the candidates in a review queue.
9.  User edits, rejects or approves individual clips.
10. User selects one or more connected destination accounts.
11. User configures post text, hashtags, thumbnail/cover where
    supported, and publication timing.
12. User confirms the publishing batch.
13. Klippd submits each post through the official platform API.
14. Klippd records each platform response and resulting post
    identifier/URL where available.
15. Klippd periodically retrieves permitted performance metrics.
16. User views clip performance and account growth in analytics.

## 2.2 Important distinction: approval vs. publishing confirmation

Use two separate concepts:

-   **Clip approval:** The user has approved the video asset itself.
-   **Publish confirmation:** The user has confirmed the destination
    account, post copy and publishing action.

Approval of a clip must not automatically publish it if the destination
or post configuration has not yet been confirmed.

Provide an optional setting for users to approve a prepared batch and
then publish it, but require a clear final confirmation unless the user
has deliberately configured a trusted automation rule. For the first
release, keep explicit confirmation before each batch publication.

## 2.3 User journey states

Project states:

-   draft
-   importing
-   queued
-   analysing
-   generating_clips
-   ready_for_review
-   partially_approved
-   approved
-   publishing
-   published
-   completed
-   failed
-   archived

Clip states:

-   candidate
-   rendering
-   ready_for_review
-   editing
-   approved
-   rejected
-   queued_for_publish
-   scheduled
-   publishing
-   published
-   publish_failed
-   archived

Do not conflate a project state with an individual clip's state. A
project may contain approved, rejected, scheduled and published clips at
the same time.

------------------------------------------------------------------------

# 3. Scope and Release Strategy

## 3.1 Phase 0 --- Repository discovery and design

-   Audit the existing application.
-   Confirm framework and deployment architecture.
-   Identify existing auth, database, storage and job processing.
-   Confirm whether any clipping pipeline already exists.
-   Produce architecture and migration plan.
-   Create product flows and screen inventory.
-   Identify platform API prerequisites and access limitations.

**Deliverable:** Approved technical plan. No broad implementation before
approval.

## 3.2 Phase 1 --- Core clipping MVP

-   Authentication and workspace/project structure
-   Video upload and asset management
-   Video metadata extraction
-   Audio extraction
-   Transcription with timestamps
-   Highlight detection
-   Candidate clip generation
-   Vertical video rendering
-   Basic smart reframing
-   Caption generation and rendering
-   Candidate review
-   Basic clip editing
-   Export/download
-   Processing progress and failure recovery

## 3.3 Phase 2 --- Social connections and publishing

Implement one platform integration at a time, beginning with the
platform whose official API access and review requirements can be
satisfied first.

-   Social connections page
-   OAuth authorization and callback
-   Connected account display
-   Token storage and refresh where supported
-   Permission/scope display
-   Account selection
-   Per-platform publishing capability checks
-   Post copy and hashtag editor
-   Immediate publishing where supported
-   Scheduling through Klippd where supported
-   Publish queue and status tracking
-   Retry and error handling
-   Disconnect/revoke connection

Do not promise identical publishing capabilities across all platforms.
Features vary by API, account type, region, app review status and
platform policy.

## 3.4 Phase 3 --- Analytics

-   Published post records
-   Metrics synchronization jobs
-   Normalized metric model
-   Per-post performance
-   Account-level growth trends
-   Date filters
-   Platform comparison where metrics are comparable
-   Last-synced timestamp
-   Data availability explanations
-   Analytics export

## 3.5 Phase 4 --- Advanced automation and SaaS

-   Batch publishing
-   Scheduling calendar
-   Brand kits
-   Caption and post templates
-   Team roles and approvals
-   Automation rules
-   Usage metering and billing
-   Agency workspaces
-   Advanced performance insights
-   Additional platform integrations

------------------------------------------------------------------------

# 4. Functional Requirements

## 4.1 Authentication and workspaces

Users need secure account access. Support:

-   Sign up, sign in, sign out
-   Password reset or supported passwordless flow
-   Email verification where applicable
-   User profile
-   Workspace creation
-   Workspace membership and roles
-   Workspace-level data isolation

Suggested roles:

-   owner
-   admin
-   editor
-   reviewer
-   viewer

For the first individual-user release, roles can be minimal, but the
data model should not make team support difficult later.

## 4.2 Source video import

Support direct upload first. A URL import feature may be offered only
when the source provider offers an authorized, supported import method.

Important: A YouTube URL is not automatically permission to download or
extract the underlying video. Do not build a downloader that bypasses
YouTube restrictions, access controls or terms. Offer these compliant
paths:

-   Upload a local video file the user owns or is licensed to use.
-   Connect an authorized cloud storage source.
-   Use an official provider API only where the intended use and
    permissions are supported.
-   For a video URL that cannot be imported, explain that the user must
    upload an authorized copy.

Import requirements:

-   File type and size validation
-   Duration and resolution inspection
-   Upload progress
-   Resumable or multipart uploads for large files where practical
-   Signed upload URLs
-   Malware scanning or safe file validation
-   Storage lifecycle and deletion controls
-   Source ownership/rights confirmation

Record source metadata: filename, MIME type, size, duration, width,
height, frame rate, codec, checksum, storage key, owner, project and
upload timestamp.

## 4.3 AI analysis and clip generation

Pipeline stages:

1.  Validate source.
2.  Extract metadata.
3.  Extract audio.
4.  Transcribe speech.
5.  Align words to timestamps where feasible.
6.  Identify speakers where supported.
7.  Analyse scenes and visual context.
8.  Detect candidate highlights.
9.  Evaluate context completeness and clip boundaries.
10. Rank candidates.
11. Generate clip specifications.
12. Render clips.
13. Reframe to target aspect ratio.
14. Render captions and style.
15. Validate output.
16. Mark clips ready for review.

Target batch: approximately 7--10 clips when the source contains enough
suitable material. Never force the system to generate 10 low-quality
clips merely to hit a quota. Return fewer clips when appropriate and
explain why.

Candidate quality should consider:

-   Clear standalone meaning
-   Strong opening
-   Interesting or useful content
-   Narrative coherence
-   Complete thought
-   Minimal awkward cut-offs
-   Speech/audio quality
-   Visual suitability
-   Duration suitability
-   Redundancy with other candidates

Treat any scoring formula as an internal ranking aid, not a claim of
predicted virality. Benchmark against human review.

Each candidate should include: - start and end timestamps - title
suggestion - short explanation of why it was selected - transcript
excerpt - confidence/quality indicators - recommended aspect ratio -
detected speaker information if available - generated asset reference -
editing metadata

## 4.4 Editing

Provide two modes.

### Simple mode

-   Preview clip
-   Change start/end points
-   Choose caption style
-   Edit caption text
-   Select aspect ratio
-   Choose crop/reframe option
-   Set title and post copy
-   Approve or reject

### Advanced mode

-   Timeline
-   Video and audio tracks
-   Caption track
-   Trim and split
-   Crop and position
-   Text overlays
-   Caption timing and style
-   Basic audio controls
-   Undo/redo
-   Preview
-   Version history

Switching between simple and advanced mode must not discard edits.

## 4.5 Review and approval

The review screen is a core product experience.

Requirements:

-   Grid/list of generated clips
-   Video preview
-   Clip duration and title
-   Source timestamps
-   Edit action
-   Approve action
-   Reject action
-   Bulk approve selected
-   Bulk reject selected
-   Filter by status
-   Select approved clips for publishing
-   Clear count of approved, rejected and awaiting review

Do not make a user approve clips accidentally. Use explicit controls and
visible status changes.

## 4.6 Social account connections

Create a dedicated **Connected Accounts** area.

Display for each connection:

-   Platform name and icon
-   Account display name
-   Account handle/identifier where provided
-   Account type where provided
-   Connection status
-   Granted permissions/scopes in understandable language
-   Connected date
-   Last successful sync
-   Token/authorization health
-   Reconnect action if authorization expires
-   Disconnect action

Connection statuses:

-   not_connected
-   authorizing
-   connected
-   needs_reauthorization
-   permission_limited
-   disconnected
-   error

Use official OAuth authorization flows. The user must be able to see
which account they are connecting and what permissions are requested.

Do not ask users to paste passwords, session cookies or private tokens
into Klippd.

## 4.7 Platform integration strategy

Build a provider abstraction so that the publishing workflow is not
tightly coupled to one social network.

Suggested interface:

``` python
class SocialPlatformProvider:
    def get_authorization_url(self, state: str) -> str: ...
    def exchange_code(self, code: str) -> TokenSet: ...
    def refresh_token(self, connection) -> TokenSet: ...
    def get_connected_accounts(self, connection): ...
    def get_capabilities(self, account): ...
    def publish_video(self, account, media, post_options): ...
    def get_post_status(self, account, platform_post_id): ...
    def fetch_post_metrics(self, account, platform_post_id): ...
    def fetch_account_metrics(self, account, date_range): ...
    def revoke_connection(self, connection): ...
```

This is an architectural contract, not a requirement to force every
provider to implement unsupported methods. Return a clear `unsupported`
capability when an API does not expose a feature.

Provider adapter responsibilities:

-   OAuth and token lifecycle
-   Platform-specific account lookup
-   Permission validation
-   Media requirements
-   Publishing request format
-   Asynchronous publishing status
-   Platform-specific error mapping
-   Metrics retrieval
-   Rate limit handling
-   API versioning

### TikTok

Treat TikTok as a priority integration candidate, but do not assume that
every TikTok account or developer application can publish through the
API.

Before implementation, verify current official TikTok developer
documentation and app permissions for: - Login/authorization - Account
identity - Video publishing/content posting - Direct post
vs. upload/draft flow - Creator/account eligibility - Required user
consent and privacy disclosures - Video specifications and
restrictions - Publishing status retrieval - Available video metrics -
Available account metrics - App review and production access
requirements

The API may require a user-facing confirmation flow or may only support
an upload/draft workflow for some applications. Design the UX to
accommodate both: - **Direct publish:** Klippd submits the post and
receives a platform result. - **Send to platform for finalization:**
Klippd uploads the content, then the user completes the final step in
the platform app/site.

Never label a draft/upload as "Published." Use truthful states.

### Other platforms

Potential later integrations: - YouTube - Instagram - Facebook -
LinkedIn - X

Each integration must be separately researched and capability-tested. Do
not assume that an API supports publishing, scheduling, analytics or all
account types equally.

## 4.8 Publishing workflow

Publishing must be a durable background workflow.

For each approved clip:

1.  User selects destination account(s).
2.  Klippd checks the connection and required permissions.
3.  Klippd checks platform capabilities and media requirements.
4.  User reviews the final video preview.
5.  User edits post caption, hashtags and available metadata.
6.  User chooses publish now or schedule, where supported.
7.  Klippd displays a final confirmation.
8.  User confirms.
9.  Klippd creates a publish job.
10. Worker submits the media to the provider.
11. Worker polls or receives status updates as required.
12. Klippd records the platform post ID and URL when available.
13. UI updates to published, scheduled, processing,
    awaiting_platform_action or failed.

### Important safety and reliability requirements

-   Only clips with `approved_at` set by an authorized user may be
    submitted.
-   Publish confirmation must be recorded with actor, timestamp,
    destination and content version.
-   A clip edited after approval must return to review or require
    renewed approval.
-   Use idempotency keys to prevent duplicate posts.
-   Do not blindly retry a publish request if the provider may already
    have accepted it. First reconcile status using provider identifiers
    or request state.
-   Respect provider rate limits and publishing quotas.
-   Never publish to a different account than the one shown in the
    confirmation UI.
-   Never silently change the caption or video after approval.
-   Make failures understandable and actionable.
-   Support cancellation before submission where possible.
-   Once the provider has accepted a post, explain that cancellation or
    deletion may need to happen on the platform itself.

### Publishing modes

MVP: - Publish now - Publish to one or more selected accounts if the
provider supports it - View publication result

Later: - Schedule date/time - Calendar - Batch queue - Recurring
automation rules - Approval workflows for teams

Scheduling should be implemented by Klippd's own scheduler unless the
provider has a reliable native scheduling endpoint. Store times in UTC
and display them in the user's chosen timezone.

## 4.9 Post copy and metadata

Per destination platform, allow:

-   Caption/post text
-   Hashtags
-   Title where supported
-   Thumbnail/cover selection where supported
-   Visibility/audience settings where supported
-   Disclose paid promotion or other required labels where relevant
-   Platform-specific options

Do not reuse the exact same metadata blindly across platforms. Show
platform-specific previews and character/format constraints.

AI may suggest captions and hashtags, but the user must be able to edit
them. The user must see the final copy before confirming publication.

## 4.10 Analytics

Analytics is a major product differentiator.

### Post-level analytics

Where the official platform API exposes them, retrieve metrics such as:

-   Views or plays
-   Reach or impressions
-   Likes
-   Comments
-   Shares
-   Saves
-   Engagement rate, only when its formula and denominator are clearly
    defined
-   Average watch time
-   Total watch time
-   Completion rate
-   Clicks or profile actions where available

Metric availability differs by platform, account type, post type,
permission and API version. Do not display unsupported metrics as zero.
Display "Not available from this platform" or "Permission required."

### Account-level analytics

Where supported, retrieve:

-   Follower count
-   Follower change over time
-   Profile views
-   Reach/impressions
-   Views/plays
-   Engagement summaries
-   Other provider-approved account insights

Show: - Current value - Change over selected period - Time series - Date
range - Last successful sync - Platform and account identity

Do not imply that a specific Klippd clip caused account growth. Show
correlations and time trends, not unsupported causal claims.

### Analytics refresh

-   Sync shortly after publication when the API permits.
-   Schedule subsequent refreshes based on platform rate limits and
    metric update behaviour.
-   Store timestamped snapshots rather than overwriting all history.
-   Make sync jobs idempotent.
-   Handle delayed or revised platform metrics.
-   Track last attempted sync and last successful sync.
-   Surface stale data.
-   Allow manual refresh within reasonable limits.

### Cross-platform comparisons

Only compare metrics with the same meaning and definition. If TikTok
views and another platform's impressions are not equivalent, do not
present them as directly interchangeable.

Use platform-specific labels and explain metric definitions.

------------------------------------------------------------------------

# 5. UX / UI Specification

## 5.1 Visual direction

Build a premium, focused creative SaaS interface. Avoid a generic admin
dashboard aesthetic.

Suggested initial visual system (not final brand identity):

-   Background: `#101113`
-   Surface: `#191B1F`
-   Elevated surface: `#22252A`
-   Primary text: `#F5F5F3`
-   Secondary text: `#9B9DA4`
-   Accent: `#B7F36B`
-   Border: `#303238`
-   Success: `#54C98B`
-   Warning: `#E7B45A`
-   Error: `#ED7272`

Use the accent sparingly for primary actions, progress and selected
states. Maintain contrast and accessible focus indicators.

Use: - Strong typography hierarchy - Consistent spacing - High-quality
video thumbnails - Restrained motion - Clear processing states -
Responsive layouts - Keyboard accessibility

## 5.2 Main navigation

Recommended navigation:

-   Overview
-   Create / AI Clipping
-   Projects
-   Review Queue
-   Publishing
-   Content Calendar
-   Analytics
-   Connected Accounts
-   Brand Kit
-   Templates
-   Usage & Billing
-   Settings

Do not expose every navigation item if the feature is not implemented.
Use disabled/coming-soon states only when they are honest and useful.

## 5.3 Required screens

### A. Landing page

-   Product promise
-   Short explanation of workflow
-   Product screenshots or real demo
-   Supported platform list only when actually supported
-   CTA to sign up
-   Trust, privacy and rights messaging

### B. Dashboard

-   New project action
-   Recent projects
-   Processing jobs
-   Clips awaiting review
-   Scheduled/published posts
-   Connected account health
-   High-level performance summary

### C. New project / import

-   Upload video
-   Supported source information
-   Rights/authorization confirmation
-   Upload progress
-   Source metadata
-   Error recovery

### D. Clip generation setup

-   Target clip count (suggested default 7--10)
-   Target duration
-   Aspect ratio
-   Content style or intent
-   Caption style
-   Speaker/crop preference
-   Advanced settings collapsed by default

### E. Processing workspace

-   Current processing stage
-   Progress where measurable
-   Completed stages
-   Estimated time only if a reliable estimate exists
-   Error detail and retry action
-   Safe navigation away from page

### F. Review queue

-   Candidate clip cards
-   Preview player
-   Transcript excerpt
-   AI selection rationale
-   Approve/reject/edit
-   Bulk actions
-   Filters and status counts

### G. Clip editor

-   Simple and advanced modes
-   Video preview
-   Timeline in advanced mode
-   Captions
-   Crop controls
-   Save version
-   Re-approval if material changes occur

### H. Publishing composer

-   Approved clips only
-   Connected account selector
-   Platform-specific post preview
-   Caption and hashtag editor
-   Thumbnail/cover if supported
-   Immediate/scheduled choice where supported
-   Capability warnings
-   Final confirmation

### I. Publishing queue

-   Queued
-   Scheduled
-   Submitting
-   Processing on platform
-   Awaiting user action
-   Published
-   Failed
-   Retry/reconcile action

### J. Connected accounts

-   Connect platform
-   Account identity
-   Permissions and connection status
-   Reconnect
-   Disconnect
-   Last sync
-   Explanation of what data Klippd can access

### K. Analytics

-   Account selector
-   Platform selector
-   Date range
-   Account growth chart
-   Published content table
-   Per-post performance
-   Metric definitions
-   Last synced timestamp
-   Data unavailable/permission-required states

### L. Settings and privacy

-   Profile
-   Workspace
-   Timezone
-   Connected services
-   Data retention
-   Export data
-   Delete project/source asset
-   Delete account
-   Disconnect social accounts
-   Privacy and consent

## 5.4 Publishing UX details

The publishing composer must make these facts unmistakable:

-   Which video is being published
-   Which account receives it
-   Which platform receives it
-   The exact post copy
-   The selected publication time
-   Whether this is direct publishing or a platform handoff
-   Any platform limitation
-   The final confirmation action

Use a confirmation step for batch publication that summarizes the number
of clips and destination accounts. Avoid accidental mass posting.

## 5.5 Analytics UX details

Never show a blank chart without explanation.

Possible empty states: - Connect an account to view analytics. - Publish
a clip to start collecting post performance. - This platform does not
expose this metric through the current API permissions. - Metrics have
not synced yet. - Data is delayed by the platform. - Reconnect the
account to restore access.

------------------------------------------------------------------------

# 6. Recommended Technical Architecture

Adapt to the repository. The following is a reference architecture, not
permission to rewrite a working codebase.

## 6.1 Architectural style

Use a modular monolith for the core application with independent
asynchronous workers. Avoid premature microservices.

Suggested logical modules:

-   Identity and access
-   Workspaces
-   Projects and assets
-   Video ingestion
-   Transcription
-   AI analysis
-   Clip generation
-   Editing
-   Rendering
-   Social connections
-   Publishing
-   Analytics
-   Billing and usage
-   Notifications
-   Audit and compliance

## 6.2 Reference stack

If the repository has no established stack, consider:

Frontend: - Next.js - React - TypeScript - Tailwind CSS - shadcn/ui or
an equivalent accessible component system

Backend: - Python - FastAPI - SQLAlchemy - Alembic

Data and jobs: - PostgreSQL - Redis - Celery or another durable job
system

Media: - FFmpeg - Whisper or a suitable transcription provider -
Word-level alignment where required - OpenCV / MediaPipe or an
equivalent vision solution

Storage: - S3-compatible object storage - Private buckets - Signed
upload/download URLs

Operations: - Docker - Structured logging - Error tracking - Metrics and
tracing - Worker health checks

Use provider abstractions for AI, storage and social platforms. Do not
hard-code one vendor into business logic.

## 6.3 Processing architecture

A typical pipeline:

`API -> database -> job queue -> worker -> object storage -> database event/status -> UI`

Suggested worker queues: - ingestion - transcription - analysis -
vision - rendering - publishing - analytics_sync - notifications

Every job should have: - unique ID - workspace and project scope -
status - attempt count - idempotency key where appropriate -
created/started/completed timestamps - error code and safe error
message - structured stage output - retry policy - correlation ID

Do not keep long-running video work inside a normal HTTP request.

## 6.4 Event-driven internal workflow

Use explicit internal events or domain service calls for meaningful
state changes, for example:

-   asset.upload.completed
-   transcription.completed
-   analysis.completed
-   clip.render.completed
-   clip.approved
-   clip.approval.revoked
-   publish.confirmed
-   publish.submitted
-   publish.completed
-   publish.failed
-   metrics.sync.completed

An event should be persisted reliably (transactional outbox pattern is
recommended when appropriate) so that database changes and downstream
job dispatch do not become inconsistent.

------------------------------------------------------------------------

# 7. Data Model and Database Requirements

Use UUID primary keys, UTC timestamps, foreign keys, indexes and
workspace scoping. Use JSON only for genuinely flexible
provider-specific configuration or payloads; do not hide core queryable
data in arbitrary JSON.

The following is a logical schema. Adapt naming and existing
conventions.

## 7.1 Existing/core entities

### users

-   id
-   email
-   password_hash or external_auth_id
-   display_name
-   timezone
-   created_at
-   updated_at
-   deleted_at

### workspaces

-   id
-   name
-   owner_user_id
-   created_at
-   updated_at

### workspace_members

-   id
-   workspace_id
-   user_id
-   role
-   created_at

### projects

-   id
-   workspace_id
-   created_by
-   title
-   description
-   status
-   settings_json
-   created_at
-   updated_at
-   archived_at

### assets

-   id
-   workspace_id
-   project_id
-   asset_type
-   storage_key
-   original_filename
-   mime_type
-   file_size
-   duration_ms
-   width
-   height
-   frame_rate
-   checksum
-   processing_status
-   created_at
-   deleted_at

### processing_jobs

-   id
-   workspace_id
-   project_id
-   asset_id
-   job_type
-   status
-   progress
-   attempt_count
-   idempotency_key
-   input_json
-   output_json
-   error_code
-   error_message
-   started_at
-   completed_at
-   created_at

### transcripts

-   id
-   asset_id
-   language
-   full_text
-   provider
-   status
-   created_at

### transcript_segments

-   id
-   transcript_id
-   start_ms
-   end_ms
-   text
-   speaker_id
-   confidence

### clip_candidates

-   id
-   project_id
-   start_ms
-   end_ms
-   title
-   rationale
-   transcript_excerpt
-   score
-   status
-   created_at

### clips

-   id
-   workspace_id
-   project_id
-   candidate_id
-   asset_id
-   title
-   duration_ms
-   aspect_ratio
-   status
-   current_version_id
-   approved_by
-   approved_at
-   created_at
-   updated_at

### edit_versions

-   id
-   clip_id
-   version_number
-   edit_config_json
-   rendered_asset_id
-   created_by
-   created_at

### caption_styles

-   id
-   workspace_id
-   name
-   style_config_json
-   created_at

### brand_kits

-   id
-   workspace_id
-   name
-   brand_config_json
-   created_at
-   updated_at

## 7.2 Social integration entities

### social_platforms

Represents supported provider types. - id - key (e.g. `tiktok`) -
display_name - enabled - created_at

### social_connections

One authorized connection for a user's workspace. - id - workspace_id -
connected_by_user_id - platform_id - provider_account_id -
account_handle - account_display_name - account_type -
encrypted_access_token - encrypted_refresh_token - token_expires_at -
granted_scopes - connection_status - last_successful_sync_at -
connected_at - disconnected_at - provider_metadata_json

Constraints: - Store tokens encrypted at rest using a managed key or
application encryption service. - Never return token values to the
frontend. - Unique constraints should prevent duplicate active
connections for the same provider account in the same workspace where
appropriate. - Consider token rotation and revocation.

### social_account_snapshots

-   id
-   social_connection_id
-   captured_at
-   follower_count
-   following_count where available
-   post_count where available
-   reach
-   impressions
-   views
-   likes
-   comments
-   shares
-   raw_metrics_json
-   availability_metadata_json

Only store metrics actually returned by the provider. Nullable fields
mean unavailable, not zero.

### social_posts

Represents one destination publication for one clip. - id -
workspace_id - clip_id - social_connection_id - platform -
platform_post_id - platform_post_url - post_text - hashtags_json -
media_asset_id - content_version_id - publish_mode - scheduled_at -
confirmed_by_user_id - confirmed_at - status - submitted_at -
published_at - last_status_checked_at - last_error_code -
last_error_message - idempotency_key - provider_response_metadata_json -
created_at - updated_at

A single clip published to three accounts creates three social_posts
records.

### social_post_metrics

-   id
-   social_post_id
-   captured_at
-   views
-   reach
-   impressions
-   likes
-   comments
-   shares
-   saves
-   clicks
-   average_watch_time_ms
-   total_watch_time_ms
-   completion_rate
-   engagement_rate
-   raw_metrics_json
-   availability_metadata_json

Use nullable metrics. Keep snapshots so that time-series changes can be
analysed.

### social_publish_jobs

-   id
-   social_post_id
-   status
-   attempt_count
-   idempotency_key
-   provider_request_id
-   last_error_code
-   last_error_message
-   started_at
-   completed_at
-   created_at

### social_sync_jobs

-   id
-   social_connection_id
-   sync_type
-   status
-   started_at
-   completed_at
-   attempt_count
-   last_error_code
-   last_error_message
-   created_at

## 7.3 Approval and audit entities

### approval_records

-   id
-   clip_id
-   content_version_id
-   action (approved, rejected, revoked)
-   actor_user_id
-   reason
-   created_at

### publish_confirmations

-   id
-   social_post_id
-   actor_user_id
-   confirmed_content_version_id
-   confirmed_post_text
-   confirmed_destination_account_id
-   confirmed_at
-   confirmation_method

### audit_logs

-   id
-   workspace_id
-   actor_user_id
-   action
-   resource_type
-   resource_id
-   metadata_json
-   ip_hash or appropriately minimized security metadata
-   created_at

Audit sensitive actions such as connecting/disconnecting accounts,
approving/revoking approval, confirming publication, changing
destinations and deleting assets.

## 7.4 Data integrity rules

-   A social post must reference an approved clip version.
-   If the clip's content version changes after approval, invalidate
    approval for that version.
-   A publish confirmation must refer to the exact content version and
    destination account.
-   One clip can have multiple destination posts.
-   A retry must not create a duplicate post.
-   Workspace access must be checked on every resource operation.
-   Metrics must be tied to the platform post and connection from which
    they were retrieved.
-   Disconnected accounts should not cause historical post and metric
    records to disappear.
-   Deletion and retention policies must be explicit.

------------------------------------------------------------------------

# 8. API Specification

Use `/api/v1` as a suggested base path. Match existing API conventions
if already established.

All endpoints must: - Authenticate the user. - Verify workspace
membership and role. - Validate request payloads. - Return consistent
error structures. - Enforce rate limits where appropriate. - Avoid
exposing tokens or secrets. - Use pagination for collections. - Use
idempotency for publication and other externally consequential actions.

## 8.1 Projects and assets

-   `POST /workspaces/{workspace_id}/projects`
-   `GET /workspaces/{workspace_id}/projects`
-   `GET /projects/{project_id}`
-   `PATCH /projects/{project_id}`
-   `DELETE /projects/{project_id}`
-   `POST /projects/{project_id}/uploads`
-   `POST /uploads/{upload_id}/complete`
-   `GET /assets/{asset_id}`
-   `DELETE /assets/{asset_id}`

Use signed direct-to-storage uploads for large media.

## 8.2 Clipping

-   `POST /projects/{project_id}/analysis`
-   `GET /projects/{project_id}/processing`
-   `GET /projects/{project_id}/candidates`
-   `GET /clips/{clip_id}`
-   `PATCH /clips/{clip_id}`
-   `POST /clips/{clip_id}/approve`
-   `POST /clips/{clip_id}/reject`
-   `POST /clips/{clip_id}/revoke-approval`
-   `POST /clips/{clip_id}/render`
-   `GET /clips/{clip_id}/versions`
-   `POST /clips/{clip_id}/versions`

## 8.3 Social connections

-   `GET /workspaces/{workspace_id}/social-connections`
-   `POST /workspaces/{workspace_id}/social-connections/{platform}/authorize`
-   `GET /social-connections/{connection_id}/status`
-   `POST /social-connections/{connection_id}/refresh`
-   `DELETE /social-connections/{connection_id}`

OAuth callback routes must validate state, bind the callback to the
initiating user/session and prevent CSRF.

## 8.4 Publishing

-   `GET /workspaces/{workspace_id}/publishing/capabilities`
-   `POST /clips/{clip_id}/publish-previews`
-   `POST /clips/{clip_id}/publish-confirmations`
-   `POST /social-posts`
-   `GET /social-posts`
-   `GET /social-posts/{post_id}`
-   `POST /social-posts/{post_id}/cancel`
-   `POST /social-posts/{post_id}/reconcile`
-   `POST /social-posts/{post_id}/retry`

The retry endpoint must only be enabled when the system has established
that retrying will not create a duplicate publication.

## 8.5 Analytics

-   `GET /workspaces/{workspace_id}/analytics/overview`
-   `GET /workspaces/{workspace_id}/analytics/accounts`
-   `GET /social-connections/{connection_id}/analytics`
-   `GET /social-posts/{post_id}/metrics`
-   `POST /social-connections/{connection_id}/sync`
-   `GET /workspaces/{workspace_id}/analytics/export`

Support date range, platform, connection and project filters where
meaningful.

## 8.6 Notifications and live progress

Use SSE initially for processing and publishing status if it fits the
current architecture. WebSockets are optional where true bidirectional
communication is required.

Events may include: - upload progress - processing stage changed - clips
ready - approval changed - publishing submitted - publishing completed -
publishing failed - metrics synced - connection requires reauthorization

Always retain a normal API polling fallback.

------------------------------------------------------------------------

# 9. Security, Privacy and Compliance

This area is a release blocker, not a later polish task.

## 9.1 OAuth and tokens

-   Use official OAuth flows only.
-   Validate OAuth `state`.
-   Use PKCE where required or supported.
-   Request least-privilege scopes.
-   Explain requested permissions before authorization.
-   Encrypt tokens at rest.
-   Keep secrets server-side.
-   Never log access tokens, refresh tokens, authorization codes or
    sensitive provider payloads.
-   Implement token expiry and refresh handling.
-   Support disconnect and revocation.
-   Remove or invalidate stored credentials when a user disconnects,
    subject to provider requirements and audit needs.
-   Monitor app permission changes and provider API deprecations.

## 9.2 Workspace authorization

-   Every project, clip, asset, social connection, post and analytics
    query must be workspace-scoped.
-   Never trust a workspace ID supplied by the client without checking
    membership.
-   Apply role-based access control.
-   Prevent insecure direct object reference vulnerabilities.
-   Use signed URLs with short expiry for private media.
-   Ensure one workspace cannot access another workspace's files or
    connected accounts.

## 9.3 User consent and transparency

Users must understand: - Which social account is connected. - Which
permissions are granted. - What data Klippd reads. - What actions Klippd
can take. - Whether publishing is direct or requires finalization on the
platform. - How to disconnect. - How to delete their content and data.

## 9.4 Content rights

-   Require users to confirm that they own or are authorized to process
    the source content.
-   Do not bypass DRM, paywalls, access controls or platform
    restrictions.
-   Do not build a feature designed to download videos from a URL where
    doing so is not authorized.
-   Provide a report/takedown contact path as appropriate.
-   Define retention and deletion procedures.

## 9.5 Data privacy

-   Publish a clear privacy policy before production launch.
-   Collect only data required for the product.
-   Define retention periods for source files, generated clips, logs and
    analytics.
-   Support account deletion and data export where required.
-   Avoid retaining raw provider payloads longer than necessary.
-   Do not use connected-account content or metrics for unrelated
    purposes without clear consent.
-   Restrict staff/admin access to user content.

## 9.6 Operational security

-   Rate-limit auth, OAuth, uploads, publishing and sync endpoints.
-   Validate media files and protect against malformed media.
-   Use secure headers and CSRF protections where relevant.
-   Keep dependencies updated.
-   Add audit logging.
-   Back up the database.
-   Test restore procedures.
-   Separate development, staging and production credentials.

------------------------------------------------------------------------

# 10. Reliability and Background Processing

## 10.1 Job states

Common job states: - pending - queued - running - awaiting_provider -
succeeded - failed - retrying - cancelled

Use explicit state transitions. Reject invalid transitions.

## 10.2 Retry strategy

-   Retry transient network errors with exponential backoff and jitter.
-   Do not retry permanent authorization or validation errors.
-   Respect provider `Retry-After` headers.
-   Apply bounded retry counts.
-   Send exhausted jobs to a dead-letter or failed-job queue.
-   Provide operator visibility and safe manual recovery.

## 10.3 Publishing idempotency

Publishing is an external side effect. Implement strong safeguards.

-   Generate an idempotency key for each intended publication.
-   Persist the request before sending it.
-   Record provider request identifiers.
-   On timeout, reconcile with the provider before retrying.
-   Do not assume a timeout means the provider rejected the post.
-   Protect against duplicate user clicks.
-   Use database uniqueness constraints where possible.

## 10.4 Observability

Track: - upload success/failure - processing duration by stage -
transcription errors - rendering failures - queue depth and worker
health - OAuth failures - token refresh failures - publish
success/failure - provider rate limits - analytics sync freshness - cost
per source minute and generated clip - storage usage

Logs must be structured and must not contain secrets.

------------------------------------------------------------------------

# 11. AI and Media Quality

## 11.1 Highlight quality

Create an evaluation dataset with varied content: - podcasts -
interviews - webinars - presentations - educational videos - solo
commentary - multi-speaker conversations - screen recordings - videos
with background music - different accents, speaking speeds and recording
qualities

Evaluate: - coherence - complete thoughts - useful context - start/end
boundaries - transcript accuracy - speaker attribution - redundancy -
crop quality - caption timing - export quality

Use human review as a benchmark. Do not optimize only for clip count.

## 11.2 Reframing

-   Support 9:16 as the default short-form format.
-   Keep the active speaker or important visual subject within frame
    where possible.
-   Handle multiple speakers and scene changes.
-   Avoid unstable crop movement.
-   Provide manual crop override.
-   Preserve safe areas for captions and platform UI overlays.

## 11.3 Captions

-   Word-level timing where feasible.
-   Correct punctuation and capitalization.
-   User-editable transcript.
-   Multiple caption styles.
-   Brand colour and font settings.
-   Avoid text clipping and unsafe screen edges.
-   Verify subtitle timing against final rendered video.

## 11.4 Rendering validation

Before marking a clip ready: - Verify output exists. - Verify
duration. - Verify expected resolution and aspect ratio. - Verify audio
stream. - Verify file can be decoded. - Verify captions are inside safe
area. - Verify output file size and codec compatibility for target
platform.

------------------------------------------------------------------------

# 12. Testing Strategy

## 12.1 Unit tests

-   State transitions
-   Clip approval rules
-   Version invalidation
-   Permission checks
-   OAuth state validation
-   Token expiry logic
-   Provider error mapping
-   Metric normalization
-   Idempotency generation
-   Scheduling/timezone conversion

## 12.2 Integration tests

-   Upload and storage
-   Processing queue
-   Transcription provider
-   Rendering pipeline
-   Social provider sandbox/test mode where available
-   OAuth callback
-   Token refresh
-   Publish status reconciliation
-   Analytics sync
-   Database migrations

Use provider mocks only in automated tests. Clearly distinguish mocks
from production integration.

## 12.3 End-to-end tests

Critical scenarios:

1.  User creates project and uploads video.
2.  Analysis completes and candidates appear.
3.  User edits a candidate.
4.  User approves a clip.
5.  User changes the clip after approval; approval is invalidated.
6.  User reconnects an expired social account.
7.  User selects the wrong account and cancels before publishing.
8.  User confirms a publication to the correct account.
9.  Provider accepts the post but the network times out; Klippd
    reconciles without duplicate posting.
10. Provider rejects the post; Klippd displays a useful error.
11. Metrics sync succeeds and appears in analytics.
12. Provider does not expose a metric; UI shows unavailable, not zero.
13. Workspace member without permission cannot publish.
14. User disconnects an account and historical analytics remain
    accessible where permitted.

## 12.4 Media benchmark tests

Maintain a small controlled set of sample videos with permission to use.
Test transcription, clip boundaries, crop stability, caption sync,
render validity and processing duration after changes to the pipeline.

------------------------------------------------------------------------

# 13. Billing and Usage Considerations

Do not finalize pricing before measuring real costs.

Potential usage dimensions: - Source video minutes - Generated clip
minutes - Rendering minutes - AI transcription/analysis usage -
Storage - Publishing/analytics operations if provider costs apply

Potential plans: - Free trial or limited free tier - Creator - Pro -
Studio/Agency

Maintain an immutable usage ledger. Correct errors with compensating
entries rather than editing historical ledger rows.

Show users their usage and limits. Do not silently stop a job without a
clear explanation.

------------------------------------------------------------------------

# 14. Environment and Configuration

Use environment variables or a secrets manager. Create a documented
`.env.example` containing placeholders only.

Potential configuration groups:

### Application

-   APP_ENV
-   APP_BASE_URL
-   API_BASE_URL
-   SECRET_KEY

### Database and jobs

-   DATABASE_URL
-   REDIS_URL
-   TASK_QUEUE configuration

### Storage

-   STORAGE_PROVIDER
-   STORAGE_BUCKET
-   STORAGE_REGION
-   STORAGE_ENDPOINT
-   STORAGE_ACCESS_KEY
-   STORAGE_SECRET_KEY

### AI providers

-   TRANSCRIPTION_PROVIDER
-   TRANSCRIPTION_API_KEY
-   LLM_PROVIDER
-   LLM_API_KEY
-   VISION_PROVIDER
-   VISION_API_KEY

### Social providers

-   TIKTOK_CLIENT_KEY
-   TIKTOK_CLIENT_SECRET
-   TIKTOK_REDIRECT_URI
-   YOUTUBE_CLIENT_ID
-   YOUTUBE_CLIENT_SECRET
-   Other provider-specific values only when those integrations are
    implemented

Never put secrets in frontend environment variables or client bundles.

Document: - How to register each OAuth application - Exact callback
URLs - Required scopes - Development vs production credentials - App
review requirements - Platform testing accounts - Token encryption key
management

Do not invent credentials or claim an integration is live before it has
been configured and tested.

------------------------------------------------------------------------

# 15. Implementation Order and Claude Work Breakdown

Claude should work in small, reviewable milestones.

## Milestone 1 --- Repository audit

Deliver: - Repository tree summary - Stack and dependency summary -
Existing feature inventory - Database schema summary - Auth and
permission summary - Storage and worker summary - UI conventions -
Deployment summary - Gap analysis - Recommended plan

No code changes unless explicitly approved.

## Milestone 2 --- Architecture and data model

Deliver: - Updated architecture diagram - Entity relationship diagram -
Migration plan - API route plan - Job/state machine definitions -
Security review

Implement only after approval.

## Milestone 3 --- Core clipping workflow

Implement: - Project creation - Upload - Processing jobs -
Transcription - Candidate generation - Rendering - Review queue -
Approval/version rules - Export

Acceptance: a user can go from authorized source file to approved
rendered clips.

## Milestone 4 --- Social connection foundation

Implement: - Provider interface - Connected accounts UI - OAuth state
and callback - Secure token storage - Account identity display -
Permission/capability checks - Disconnect/reconnect

Acceptance: a real test account can connect using the official provider
flow. No fake connection state.

## Milestone 5 --- Publishing

Implement: - Publishing composer - Destination selection -
Platform-specific metadata - Approval and version checks - Final publish
confirmation - Publish queue - Idempotency - Provider status
reconciliation - Error handling

Acceptance: a test publication succeeds through the official API, and
the resulting platform status is reflected accurately in Klippd.

## Milestone 6 --- Analytics

Implement: - Metrics provider adapter - Sync jobs - Metric snapshots -
Account growth chart - Post performance table - Metric availability
metadata - Sync freshness UI

Acceptance: real metrics from a connected test account appear with
accurate timestamps and availability labels.

## Milestone 7 --- Hardening and release

Implement and verify: - Security review - Privacy and rights flows -
Error monitoring - Queue monitoring - Backups - Rate limits - Data
deletion - Accessibility - Responsive design - Performance - Deployment
and rollback - User documentation

------------------------------------------------------------------------

# 16. Acceptance Criteria

The release is not complete until these criteria are satisfied.

## Core product

-   User can create a project.
-   User can upload an authorized source video.
-   System can analyse it asynchronously.
-   System can produce suitable short clips.
-   User can preview and edit candidates.
-   User can approve or reject candidates.
-   Edits after approval invalidate approval when they affect the
    published content.

## Social connections

-   User can connect a real supported account through official OAuth.
-   Account identity is shown accurately.
-   Permissions are disclosed.
-   Tokens are never exposed to the browser.
-   User can disconnect.
-   Expired authorization is handled gracefully.

## Publishing

-   Only approved clip versions can be published.
-   User sees exact destination and final copy.
-   User confirms publication.
-   Each destination has its own publication record.
-   Duplicate submissions are prevented or reconciled.
-   Platform processing and final publication states are distinguished.
-   Failures are visible and actionable.
-   Unsupported platform functionality is not represented as available.

## Analytics

-   Metrics are sourced from provider APIs.
-   Unsupported metrics are shown as unavailable, not zero.
-   Metrics have timestamps.
-   Account growth is shown over a selected period where data exists.
-   Historical snapshots are retained according to the privacy policy.
-   Stale or failed syncs are visible.

## Quality

-   No critical cross-workspace data access.
-   No secrets in logs or client code.
-   Automated tests cover approval and publishing safeguards.
-   Background jobs recover from transient failures.
-   UI works on desktop and mobile.
-   Deployment and rollback are documented.

------------------------------------------------------------------------

# 17. Decisions Claude Must Not Make Silently

Ask the product owner before committing to:

-   Final logo, typography and full brand identity
-   Cloud provider and region
-   Paid AI providers and cost ceilings
-   Exact free and paid usage limits
-   Pricing
-   Social platform priority if API access is uncertain
-   Whether a platform's upload/draft flow is acceptable for MVP
-   Data retention periods
-   Team approval requirements
-   Whether scheduled publishing is MVP or later
-   Whether source URL imports are included beyond supported official
    integrations
-   Whether the product will support user-uploaded custom fonts/music
-   Whether automated posting can be enabled as a trusted workflow after
    initial confirmation

For anything dependent on a changing external platform API, research the
current official documentation and record: - Documentation URL - Date
checked - Required app permissions - App review status - Supported
account types - Publish flow - Analytics fields - Rate limits - Known
limitations

Do not use outdated blog posts as the final authority for platform API
capabilities.

------------------------------------------------------------------------

# 18. Final Direction to Claude

Build Klippd as a dependable content workflow, not a demo that happens
to generate videos.

The product's defining experience is:

**One source video → multiple useful clips → human approval → controlled
publishing → measurable performance.**

The highest priorities are:

1.  Reliable clip quality.
2.  A fast, clear approval experience.
3.  Safe and dependable social account connections.
4.  Publishing that never bypasses user approval.
5.  Honest status reporting and duplicate prevention.
6.  Analytics based on metrics actually exposed by the platform.
7.  An architecture that allows more platforms to be added without
    rewriting the product.

Begin by auditing the existing repository and returning the findings and
proposed plan. Do not start coding until the product owner approves that
plan.

When implementation is authorized, work milestone by milestone. At the
end of every milestone, report: - What changed - Files created or
modified - Database migrations - Environment variables added - Tests run
and results - Manual verification steps - Known limitations - Decisions
needed before the next milestone

**The goal is a production-minded Klippd foundation that can grow into a
complete AI content creation, publishing and analytics platform.**

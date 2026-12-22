"""Request and response schemas for the JSON API, split by domain.

One module per router-facing domain -- `auth`, `admin`, `entries`, `journals`,
`prompts`, `facts`, `reactions`, `notifications`, `search`, `sync`, `imports` -- plus
`common` for the validators more than one of them needs. Every public name is
re-exported here, so routers and tests keep importing from `evertold.api.schemas` and
never need to know which module a model lives in.

Two absences are deliberate. `export` has no module: the archive endpoint streams a
`FileResponse` and puts nothing on the wire as JSON. And `_`-prefixed helpers stay
inside their own module -- except `_conflict_title`, which `tests/test_import_api.py`
exercises directly and so is re-exported below.
"""

from evertold.api.schemas.admin import (
    AdminContactPatch,
    AdminPersonOut,
    AttachmentIntegrityOut,
    BackupStatusOut,
    BackupTargetOut,
    DeviceOut,
    DevicePatch,
    EmailJobOut,
    EmailStatusOut,
    GiveJournalIn,
    GivenJournalOut,
    GrantCreateIn,
    IssuedLinkOut,
    LinkOut,
    LinkReissueIn,
    LinkSendIn,
    LinkSendOut,
    NewJournalerIn,
    NewPersonOut,
    NewViewerIn,
    PersonGrantOut,
    PersonJournalOut,
    QrIn,
    RemovalImpactOut,
    SurfaceUpdate,
)
from evertold.api.schemas.attachments import (
    AttachmentCaptionIn,
    AttachmentOut,
    AttachmentTranscriptIn,
)
from evertold.api.schemas.auth import (
    AuthStatusOut,
    BootstrapIn,
    ClaimIn,
    ClaimOut,
    ClaimUnusableOut,
    ForgotPasswordIn,
    ForgotPasswordOut,
    HelpContactOut,
    LoginIn,
    MePatch,
    PersonOut,
    ResetPasswordIn,
)
from evertold.api.schemas.common import (
    normalize_optional_email,
)
from evertold.api.schemas.entries import (
    EntryCreate,
    EntryOut,
    EntryPageOut,
    EntryPatch,
    VisibilityUpdate,
)
from evertold.api.schemas.facts import (
    LifeFactCreate,
    LifeFactOut,
    LifeFactPatch,
    LifeFactSuggestIn,
)
from evertold.api.schemas.features import (
    AdminFeaturesOut,
    AdminFeaturesPatch,
    FeaturesOut,
)
from evertold.api.schemas.imports import (
    ImportConflictOut,
    ImportCountsOut,
    ImportDecisionIn,
    ImportPersonOut,
    ImportPlanOut,
    ImportResultOut,
    _conflict_title,
)
from evertold.api.schemas.journals import (
    AudienceCreate,
    AudienceOut,
    AudiencePatch,
    CadenceUpdate,
    DefaultAudienceUpdate,
    JournalAudienceOut,
    JournalOut,
    JournalReaderOut,
)
from evertold.api.schemas.notifications import (
    NotificationOut,
    NotificationPageOut,
    NotificationPrefsOut,
    NotificationPrefsPatch,
)
from evertold.api.schemas.prompts import (
    AskOut,
    AskPageOut,
    DrawIn,
    FanoutComposeIn,
    FanoutComposeOut,
    FanoutInstanceOut,
    PromptComposeIn,
    PromptOut,
    PromptPageOut,
    PromptPreviewIn,
    PromptPreviewOut,
    PromptReorderIn,
    SharedQuestionIn,
    SharedQuestionOut,
    ViewerAskIn,
)
from evertold.api.schemas.reactions import (
    ReactionIn,
    ReactionOut,
)
from evertold.api.schemas.search import (
    SearchGroupOut,
    SearchHitOut,
    SearchOut,
    SearchSnippetOut,
)
from evertold.api.schemas.sync import (
    SyncAction,
    SyncOpIn,
    SyncOpResult,
    SyncPullIn,
    SyncPullOut,
    SyncPushIn,
    SyncPushOut,
    TombstoneOut,
)
from evertold.api.schemas.transcriber import (
    TranscriberFailIn,
    TranscriberJobOut,
    TranscriberResultIn,
)

__all__ = [
    # attachments
    "AttachmentOut",
    "AttachmentCaptionIn",
    "AttachmentTranscriptIn",
    "AdminFeaturesOut",
    "AdminFeaturesPatch",
    "FeaturesOut",
    "TranscriberFailIn",
    "TranscriberJobOut",
    "TranscriberResultIn",
    # admin
    "PersonJournalOut",
    "AdminPersonOut",
    "RemovalImpactOut",
    "PersonGrantOut",
    "GrantCreateIn",
    "IssuedLinkOut",
    "NewPersonOut",
    "GivenJournalOut",
    "LinkOut",
    "LinkReissueIn",
    "LinkSendIn",
    "LinkSendOut",
    "EmailJobOut",
    "EmailStatusOut",
    "BackupTargetOut",
    "BackupStatusOut",
    "AttachmentIntegrityOut",
    "AdminContactPatch",
    "SurfaceUpdate",
    "NewJournalerIn",
    "NewViewerIn",
    "GiveJournalIn",
    "DeviceOut",
    "DevicePatch",
    "QrIn",
    # auth
    "AuthStatusOut",
    "BootstrapIn",
    "LoginIn",
    "PersonOut",
    "MePatch",
    "ClaimIn",
    "ClaimOut",
    "ClaimUnusableOut",
    "ForgotPasswordIn",
    "ForgotPasswordOut",
    "ResetPasswordIn",
    "HelpContactOut",
    # common
    "normalize_optional_email",
    # entries
    "EntryCreate",
    "EntryPatch",
    "VisibilityUpdate",
    "EntryOut",
    "EntryPageOut",
    # facts
    "LifeFactOut",
    "LifeFactCreate",
    "LifeFactPatch",
    "LifeFactSuggestIn",
    # imports
    "ImportPersonOut",
    "ImportCountsOut",
    "ImportConflictOut",
    "_conflict_title",
    "ImportPlanOut",
    "ImportDecisionIn",
    "ImportResultOut",
    # journals
    "AudienceOut",
    "JournalAudienceOut",
    "JournalReaderOut",
    "AudienceCreate",
    "AudiencePatch",
    "DefaultAudienceUpdate",
    "JournalOut",
    "CadenceUpdate",
    # notifications
    "NotificationPrefsOut",
    "NotificationPrefsPatch",
    "NotificationOut",
    "NotificationPageOut",
    # prompts
    "PromptOut",
    "SharedQuestionIn",
    "SharedQuestionOut",
    "PromptComposeIn",
    "ViewerAskIn",
    "AskOut",
    "AskPageOut",
    "PromptPageOut",
    "PromptReorderIn",
    "PromptPreviewIn",
    "FanoutInstanceOut",
    "PromptPreviewOut",
    "FanoutComposeIn",
    "FanoutComposeOut",
    "DrawIn",
    # reactions
    "ReactionIn",
    "ReactionOut",
    # search
    "SearchSnippetOut",
    "SearchHitOut",
    "SearchGroupOut",
    "SearchOut",
    # sync
    "TombstoneOut",
    "SyncPullIn",
    "SyncPullOut",
    "SyncAction",
    "SyncOpIn",
    "SyncPushIn",
    "SyncOpResult",
    "SyncPushOut",
]

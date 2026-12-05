// The agreements screens — CAG-1.2 (#6976): the list, an agreement's frame, the SLA terms editor
// and the legal-style preview; CAG-1.3 (#6977): the template gallery and its dialogs; CAG-1.4
// (#6978): the Negotiate tab — approvals, clause comments, proposals and history; CAG-1.5 (#6979):
// the Sign tab — the read-only agreement, the signature block and the signature record; CAG-1.6
// (#6980): the dashboard, which replaced the plain list; CAG-2.1 (#6981): the Data sharing tab and
// its schema picker; CAG-2.2 (#6982): the Consent tab and its dialogs; CAG-2.3 (#6983): the Renewal
// tab and its Renew and Opt out dialogs.
export { AgreementsDashboard } from './AgreementsDashboard';
export { AgreementFrame, type AgreementFrameApi, type AgreementTab } from './AgreementFrame';
export { TermsEditor } from './TermsEditor';
export { TermDialog } from './TermDialog';
export { AgreementDocument, TermsPreview } from './TermsPreview';
export { TemplateGalleryClient } from './TemplateGalleryClient';
export { UseTemplateDialog } from './UseTemplateDialog';
export { SaveAsTemplateDialog } from './SaveAsTemplateDialog';
export { LegalTextDialog } from './LegalTextDialog';
export { NegotiationView } from './NegotiationView';
export { ApprovalChecklist } from './ApprovalChecklist';
export { ClauseComments } from './ClauseComments';
export { CommentThreads } from './CommentThreads';
export { AgreementDiffView } from './AgreementDiffView';
export { ProposeDialog } from './ProposeDialog';
export { NegotiationHistory } from './NegotiationHistory';
export { SigningView } from './SigningView';
export { DataSharingEditor } from './DataSharingEditor';
export { SchemaPickerDialog } from './SchemaPickerDialog';
export { ConsentTracker } from './ConsentTracker';
export { RecordConsentDialog } from './RecordConsentDialog';
export { ConsentGrantDialog } from './ConsentGrantDialog';
export { RenewalSettings } from './RenewalSettings';
export { RenewDialog } from './RenewDialog';
export { OptOutDialog } from './OptOutDialog';
export { UsageMonitor } from './UsageMonitor';
export { RevokeConsentDialog } from './RevokeConsentDialog';
export { RecallNotices } from './RecallNotices';
export { RecallStepDialog } from './RecallStepDialog';

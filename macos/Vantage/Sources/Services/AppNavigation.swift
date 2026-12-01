import SwiftUI

/// One place that decides which screen is showing, so a feature can hand off to
/// another without reaching into the view that owns the sidebar.
///
/// Before this, `ContentView` held the selection in a private `@State` and the
/// only way across was a Notification whose payload was a string. A capture item
/// that converts into a flow draft needs to hand over the *draft itself* (not a
/// name to re-parse), and a briefing card needs to open a specific run — typed
/// payloads, not prose, is what makes those handoffs honest.
@MainActor
final class AppNavigation: ObservableObject {

    static let shared = AppNavigation()

    /// Set to switch screens. `ContentView` consumes it and clears it, so a
    /// re-render cannot silently re-navigate to a screen the person left.
    @Published private(set) var request: Request?

    struct Request: Identifiable, Equatable {
        let id = UUID()
        let destination: NavItem
        /// A flow drafted by another feature (capture, a document's action list,
        /// a saved sequence). The Flows screen shows it as an *unsaved* draft —
        /// nothing here saves or runs it.
        var flowDraft: Flow?
        /// A capture item to select when the inbox opens.
        var captureID: UUID?
        /// A flow whose history row should be expanded, for "review the failed
        /// flow" from the briefing.
        var flowID: UUID?
        /// Text to prefill a composer with. Never submitted automatically.
        var prefill: String?
        /// A mission to select when Mission Control opens. An id, not a
        /// description: the screen then reads that mission from the backend
        /// rather than searching a list by title, which is how two missions with
        /// similar goals get confused.
        var missionID: String?
        /// An artifact to select when the Artifacts screen opens.
        var artifactID: String?
    }

    private init() {}

    func go(_ destination: NavItem, flowDraft: Flow? = nil, captureID: UUID? = nil,
            flowID: UUID? = nil, prefill: String? = nil,
            missionID: String? = nil, artifactID: String? = nil) {
        request = Request(destination: destination, flowDraft: flowDraft,
                          captureID: captureID, flowID: flowID, prefill: prefill,
                          missionID: missionID, artifactID: artifactID)
    }

    /// Open one specific mission. The id travels with the request so the screen
    /// shows *that* mission instead of the first one that looks similar.
    func openMission(_ missionID: String) {
        go(.missions, missionID: missionID)
    }

    /// Open one specific artifact.
    func openArtifact(_ artifactID: String) {
        go(.artifacts, artifactID: artifactID)
    }

    func consume() { request = nil }

    // MARK: - The selected project

    /// The project the whole app is working in.
    ///
    /// Before this, "the selected project" existed only inside individual
    /// screens: the Coding screen held a path, the mission composer read
    /// whichever workspace happened to be open, and nothing carried a choice
    /// from one to the other. Selecting a project in one place and having the
    /// next screen quietly work on a different one is the failure this prevents.
    ///
    /// It holds the backend's `WorkspaceInfo` -- the code project the coding and
    /// continuation paths use -- not the unrelated `Workspace` model, which is a
    /// saved set of things to launch, and not a path or a name: the backend
    /// addresses workspaces by id, so any screen that re-derived its own
    /// selection from text would be guessing at an identity it could have been
    /// given. `nil` means no project is selected, which is a real state and not
    /// an error -- the app works globally until a person picks one.
    @Published private(set) var selectedProject: APIModels.WorkspaceInfo?

    /// Choose the project every screen should follow.
    ///
    /// Setting it is the only way to change it, so a screen cannot clear or
    /// overwrite another's selection by writing to a shared field. Callers that
    /// want to *navigate* as well pass a destination; the two are separate
    /// decisions and are kept separate here.
    func selectProject(_ workspace: APIModels.WorkspaceInfo?) {
        guard selectedProject?.workspace_id != workspace?.workspace_id else { return }
        selectedProject = workspace
    }

    /// The id every project-scoped request should carry, or nil when none is
    /// selected. Screens use this rather than re-reading the workspace list,
    /// which is how two screens end up disagreeing.
    var selectedProjectID: String? { selectedProject?.workspace_id }
}
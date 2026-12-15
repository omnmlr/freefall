/// Session-scoped display facts. An execution acknowledgement and a changed
/// frame are separate observations; neither independently verifies the task.
public struct RunObservation: Equatable, Sendable {
    public enum Action: Equatable, Sendable {
        case simulated, failed, dispatched, waitingForScreenChange, screenChanged, noScreenChangeReported

        public var caption: String {
            switch self {
            case .simulated: return "Dry-run action. No input sent."
            case .failed: return "The client reported an action failure."
            case .dispatched: return "Input dispatched. Outcome not independently verified."
            case .waitingForScreenChange: return "Input dispatched. Waiting for a screen change."
            case .screenChanged: return "Screen change reported. Outcome not independently verified."
            case .noScreenChangeReported: return "No screen change reported. Outcome not independently verified."
            }
        }
    }

    public let planner: String?
    public private(set) var action: Action?
    private var activeTaskID: String?
    private var commandID: String?

    public init(planner: String? = nil) {
        self.planner = planner.flatMap { $0.isEmpty ? nil : $0 }
    }

    public mutating func taskUpdated(_ task: TaskUpdated) {
        if task.state == "active", activeTaskID != task.task_id {
            activeTaskID = task.task_id
            commandID = nil
            action = nil
        } else if task.task_id == activeTaskID, task.state != "active" {
            activeTaskID = nil
            commandID = nil
            if action == .waitingForScreenChange { action = .noScreenChangeReported }
        }
    }

    /// Only the local executor knows whether this was real input. Inspection,
    /// no-ops and other non-input commands do not replace the last action.
    public static func acknowledgedAction(ok: Bool, via: String) -> Action? {
        guard ok else { return .failed }
        switch via {
        case "dry-run": return .simulated
        case "hid-events", "pid-events", "ax-focus", "ax-press", "ax-insert", "ax-value", "ax-confirm":
            return .dispatched
        default: return nil
        }
    }

    public mutating func commandDone(_ command: WireCommand, ok: Bool, via: String) {
        guard let observed = Self.acknowledgedAction(ok: ok, via: via) else { return }
        commandID = command.cmd_id
        // The brain only starts an app response clock for mutating planner
        // commands. Live or direct commands may have no response clock.
        if observed == .dispatched, activeTaskID != nil,
           CommandParser.parse(command.line)?.command?.isMutating == true {
            action = .waitingForScreenChange
        } else {
            action = observed
        }
    }

    public mutating func clockReported(_ clock: ClockReport) {
        guard clock.cmd_id == commandID, let ms = clock.app, ms.isFinite, ms >= 0,
              action == .waitingForScreenChange || action == .dispatched else { return }
        action = .screenChanged
    }

    public static func taskCaption(state: String, mode: String) -> String {
        switch state {
        case "active": return "In progress"
        case "queued": return "Queued"
        case "stopped": return "Stopped"
        // The existing task state may contain a planner or manual completion
        // and has no independent verification field.
        case "done": return mode == InputMode.dryRun.rawValue
            ? "Dry run ended" : "Marked complete. Outcome not independently verified."
        default: return "Status unavailable"
        }
    }
}

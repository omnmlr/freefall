import Testing
@testable import FreefallCore

@Suite struct RunObservationTests {
    private func task(_ id: String = "1", _ state: String = "active") -> TaskUpdated {
        TaskUpdated(taskID: id, state: state, title: "Open the example")
    }

    private func clock(_ id: String, app: Double?) -> ClockReport {
        ClockReport(cmd_id: id, obs: nil, net: nil, inf: nil, line: nil, disp: 2, app: app, fb: nil)
    }

    @Test func aScreenChangeIsNotIndependentVerification() throws {
        let envelope = try Envelope.decode(#"{"type":"session.created","id":"e1","ts":1,"data":{"session":"s1","provider":"ollama:local-model"}}"#)
        let c = try envelope.payload(SessionCreated.self)
        var run = RunObservation(planner: c.provider)
        #expect(run.planner == "ollama:local-model")
        run.taskUpdated(task())
        run.commandDone(WireCommand(cmdID: "c1", line: "click 4 8"), ok: true, via: "pid-events")
        #expect(run.action == .waitingForScreenChange)
        run.clockReported(clock("c9", app: 3))
        run.clockReported(clock("c1", app: nil))
        run.clockReported(clock("c1", app: -1))
        #expect(run.action == .waitingForScreenChange)
        run.clockReported(clock("c1", app: 3))
        #expect(run.action == .screenChanged)
        #expect(run.action?.caption == "Screen change reported. Outcome not independently verified.")
        run.clockReported(clock("c1", app: nil))
        #expect(run.action == .screenChanged)
    }

    @Test func simulatedReadOnlyAndUnacknowledgedActionsNeverClaimInputDispatch() {
        var run = RunObservation()
        run.taskUpdated(task())
        let command = WireCommand(cmdID: "c1", line: "click 4 8")
        run.clockReported(clock("c1", app: 3))
        #expect(run.action == nil)

        for via in ["virtual", "noop", "ax-read", "unexpected"] {
            run.commandDone(command, ok: true, via: via)
            #expect(run.action == nil)
        }
        run.commandDone(command, ok: true, via: "dry-run")
        run.clockReported(clock("c1", app: 3))
        #expect(run.action == .simulated)
        run.commandDone(command, ok: false, via: "hid-events")
        run.clockReported(clock("c1", app: 3))
        #expect(run.action == .failed)
    }

    @Test func aLateClockDoesNotResolveAnEndedOrReplacedTask() {
        var run = RunObservation()
        run.taskUpdated(task())
        run.commandDone(WireCommand(cmdID: "c1", line: "click 4 8"), ok: true, via: "ax-press")
        run.taskUpdated(task("9", "stopped"))
        #expect(run.action == .waitingForScreenChange)
        run.taskUpdated(task("1", "stopped"))
        #expect(run.action == .noScreenChangeReported)
        run.clockReported(clock("c1", app: 3))
        #expect(run.action == .noScreenChangeReported)

        run.taskUpdated(task("2"))
        #expect(run.action == nil)
        run.commandDone(WireCommand(cmdID: "c2", line: "click 4 8"), ok: true, via: "ax-press")
        run.clockReported(clock("c1", app: 3))
        #expect(run.action == .waitingForScreenChange)
        run.taskUpdated(task("2", "done"))
        #expect(run.action == .noScreenChangeReported)
    }

    @Test func directInputAndANewConnectionAreNotMistakenForPriorTaskEvidence() {
        var run = RunObservation(planner: "openai:old")
        run.commandDone(WireCommand(cmdID: "c1", line: "click 4 8"), ok: true, via: "hid-events")
        #expect(run.action == .dispatched)

        run = RunObservation(planner: nil)
        run.taskUpdated(task())
        run.clockReported(clock("c1", app: 3))
        #expect(run.planner == nil && run.action == nil)
        #expect(RunObservation.taskCaption(state: "stopped", mode: "background") == "Stopped")
        #expect(RunObservation.taskCaption(state: "done", mode: "dry-run") == "Dry run ended")
        #expect(RunObservation.taskCaption(state: "done", mode: "background")
            == "Marked complete. Outcome not independently verified.")
    }
}

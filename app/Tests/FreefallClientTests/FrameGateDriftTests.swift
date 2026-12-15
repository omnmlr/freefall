import Testing
@testable import FreefallClient

struct FrameGateDriftTests {
    @Test func reportsGradualChangesAgainstTheLastChangedFrame() {
        var gate = FrameGate(threshold: 6)
        var grid = [UInt8](repeating: 80, count: FrameGate.cols * FrameGate.rows)
        let changedCell = 10 * FrameGate.cols + 9
        #expect(gate.feed(grid, width: 1280, height: 800) == [0, 0, 1280, 800])

        grid[changedCell] = 84
        #expect(gate.feed(grid, width: 1280, height: 800) == nil)
        grid[changedCell] = 88
        #expect(gate.feed(grid, width: 1280, height: 800) == [45, 50, 5, 5])
        #expect(gate.feed(grid, width: 1280, height: 800) == nil)
    }

    @Test func detectsAnEqualLumaStatusChangeInItsOwnCell() {
        let w = FrameGate.cols, h = FrameGate.rows, stride = w * 4 + 16
        var pixels = [UInt8](repeating: 0, count: stride * h)
        let offset = 10 * stride + 9 * 4
        var gate = FrameGate()
        func keepColor() -> [Int]? {
            let grid = pixels.withUnsafeBytes {
                FrameGate.colorGrid(bytes: $0.baseAddress!, width: w, height: h, bytesPerRow: stride)
            }
            return gate.feedColor(grid, width: w, height: h)
        }
        func keepLuma() -> [Int]? {
            let grid = pixels.withUnsafeBytes {
                FrameGate.grid(bytes: $0.baseAddress!, width: w, height: h, bytesPerRow: stride)
            }
            return gate.feed(grid, width: w, height: h)
        }

        pixels[offset + 2] = 202
        pixels[offset + 3] = 255
        #expect(keepColor() == [0, 0, w, h])
        #expect(keepLuma() == [0, 0, w, h])
        // The red and green patches both have luma 60 under the original
        // gate's integer transform. Only color bytes change.
        pixels[offset + 1] = 103
        pixels[offset + 2] = 0
        #expect(keepLuma() == nil)
        #expect(keepColor() == [9, 10, 1, 1])
        #expect(keepColor() == nil)
        gate.reset()
        #expect(keepColor() == [0, 0, w, h])
        #expect(keepLuma() == [0, 0, w, h])
    }

    @Test func ignoresSmallChannelDeltasAndAlpha() {
        let w = FrameGate.cols, h = FrameGate.rows
        var pixels = [UInt8](repeating: 80, count: w * h * 4)
        var gate = FrameGate()
        func feed() -> [Int]? {
            let grid = pixels.withUnsafeBytes {
                FrameGate.colorGrid(bytes: $0.baseAddress!, width: w, height: h, bytesPerRow: w * 4)
            }
            return gate.feedColor(grid, width: w, height: h)
        }
        #expect(feed() == [0, 0, w, h])
        pixels[3] = 255
        #expect(feed() == nil)
        pixels[0] = 82
        pixels[2] = 76
        #expect(feed() == nil)
        // More change at the same point is compared to the kept frame.
        pixels[0] = 88
        pixels[2] = 72
        #expect(feed() == [0, 0, 1, 1])
        // A neighboring achromatic change still takes the luma path.
        for c in 4..<7 { pixels[c] = 100 }
        #expect(feed() == [1, 0, 1, 1])
    }
}

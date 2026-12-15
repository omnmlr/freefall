/// Cheap change detection for screen frames: a dense 256 x 160 color sample
/// grid per frame (one point every ~5 px of a 1280 px frame); a frame counts
/// as changed when any point moves by more than `threshold`. Returns the
/// changed region in frame pixels. Pure, unit tested.
///
/// The grid used to be 32 x 20 with four points per cell, which missed small
/// changes such as a few typed characters or a label update. ScreenCaptureKit
/// then stops delivering frames for the idle screen, so the brain planned and
/// verified on a frame from before the action until something else moved.
public struct FrameGate {
    public static let cols = 256, rows = 160
    public var threshold: Int
    public private(set) var last: [UInt32]?

    public init(threshold: Int = 6) { self.threshold = threshold }

    /// Sample 32-bit BGRA pixels as packed (luma, red, green, blue) values.
    /// Alpha does not describe visible changes to the captured screen.
    public static func grid(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [UInt32] {
        var out = [UInt32](repeating: 0, count: cols * rows)
        let p = bytes.assumingMemoryBound(to: UInt8.self)
        // Sample at cell centers so a cell's point is not always its first pixel.
        let xs = (0..<cols).map { min(width - 1, ($0 * width + width / 2) / cols) * 4 }
        for r in 0..<rows {
            let row = p + min(height - 1, (r * height + height / 2) / rows) * bytesPerRow
            for c in 0..<cols {
                let o = xs[c]
                let blue = UInt32(row[o]), green = UInt32(row[o + 1]), red = UInt32(row[o + 2])
                let luma = (blue * 29 + green * 150 + red * 77) >> 8
                out[r * cols + c] = (luma << 24) | (red << 16) | (green << 8) | blue
            }
        }
        return out
    }

    /// Feed a grid; returns nil when unchanged, else the changed rect
    /// `[x, y, w, h]` in a `width` x `height` frame.
    public mutating func feed(_ grid: [UInt32], width: Int, height: Int) -> [Int]? {
        guard let prev = last, prev.count == grid.count else {
            last = grid
            return [0, 0, width, height]
        }
        var minC = Int.max, minR = Int.max, maxC = -1, maxR = -1
        for i in grid.indices where Self.differs(prev[i], grid[i], threshold: threshold) {
            let r = i / Self.cols, c = i % Self.cols
            minC = min(minC, c); maxC = max(maxC, c); minR = min(minR, r); maxR = max(maxR, r)
        }
        guard maxC >= 0 else { return nil }
        // Keep the baseline until a change is reported so successive small
        // updates can accumulate instead of disappearing into heartbeats.
        last = grid
        let cw = Double(width) / Double(Self.cols), rh = Double(height) / Double(Self.rows)
        let x = Int(Double(minC) * cw), y = Int(Double(minR) * rh)
        return [x, y, Int(Double(maxC + 1) * cw) - x, Int(Double(maxR + 1) * rh) - y]
    }

    private static func differs(_ prev: UInt32, _ next: UInt32, threshold: Int) -> Bool {
        guard prev != next else { return false }
        if abs(Int(next >> 24) - Int(prev >> 24)) > threshold { return true }
        let blue = Int(next & 0xFF) - Int(prev & 0xFF)
        let green = Int((next >> 8) & 0xFF) - Int((prev >> 8) & 0xFF)
        let red = Int((next >> 16) & 0xFF) - Int((prev >> 16) & 0xFF)
        // Equal channel shifts are pure brightness. Half the spread detects
        // color-only shifts on the same 0...255 scale as the old luma score.
        return (max(blue, green, red) - min(blue, green, red)) / 2 > threshold
    }

    public mutating func reset() { last = nil }
}

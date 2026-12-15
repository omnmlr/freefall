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
    public private(set) var last: [UInt8]?
    private var lastColor: [UInt32]?

    public init(threshold: Int = 6) { self.threshold = threshold }

    /// Sample a luma grid from 32-bit BGRA pixels.
    public static func grid(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [UInt8] {
        sample(bytes, width, height, bytesPerRow, zero: UInt8(0)) { blue, green, red in
            UInt8(luma(blue, green, red))
        }
    }

    /// Capture uses a separate color baseline; alpha is deliberately ignored.
    static func colorGrid(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [UInt32] {
        sample(bytes, width, height, bytesPerRow, zero: UInt32(0)) { blue, green, red in
            (luma(blue, green, red) << 24) | (red << 16) | (green << 8) | blue
        }
    }

    private static func luma(_ blue: UInt32, _ green: UInt32, _ red: UInt32) -> UInt32 {
        (blue * 29 + green * 150 + red * 77) >> 8
    }

    private static func sample<T>(_ bytes: UnsafeRawPointer, _ width: Int, _ height: Int, _ bytesPerRow: Int,
                                 zero: T, pack: (UInt32, UInt32, UInt32) -> T) -> [T] {
        var out = [T](repeating: zero, count: cols * rows)
        let p = bytes.assumingMemoryBound(to: UInt8.self)
        // Sample at cell centers so a cell's point is not always its first pixel.
        let xs = (0..<cols).map { min(width - 1, ($0 * width + width / 2) / cols) * 4 }
        for r in 0..<rows {
            let row = p + min(height - 1, (r * height + height / 2) / rows) * bytesPerRow
            for c in 0..<cols {
                let o = xs[c]
                out[r * cols + c] = pack(UInt32(row[o]), UInt32(row[o + 1]), UInt32(row[o + 2]))
            }
        }
        return out
    }

    /// Feed a grid; returns nil when unchanged, else the changed rect
    /// `[x, y, w, h]` in a `width` x `height` frame.
    public mutating func feed(_ grid: [UInt8], width: Int, height: Int) -> [Int]? {
        let limit = threshold
        let rect = Self.changedRegion(last, grid, width: width, height: height) {
            abs(Int($1) - Int($0)) > limit
        }
        if rect != nil { last = grid }
        return rect
    }

    mutating func feedColor(_ grid: [UInt32], width: Int, height: Int) -> [Int]? {
        let limit = threshold
        let rect = Self.changedRegion(lastColor, grid, width: width, height: height) {
            Self.differs($0, $1, threshold: limit)
        }
        // Keep the old baseline through heartbeats so small shifts accumulate.
        if rect != nil { lastColor = grid }
        return rect
    }

    private static func changedRegion<T>(_ previous: [T]?, _ grid: [T], width: Int, height: Int,
                                         differs: (T, T) -> Bool) -> [Int]? {
        guard let prev = previous, prev.count == grid.count else { return [0, 0, width, height] }
        var minC = Int.max, minR = Int.max, maxC = -1, maxR = -1
        for i in grid.indices where differs(prev[i], grid[i]) {
            let r = i / Self.cols, c = i % Self.cols
            minC = min(minC, c); maxC = max(maxC, c); minR = min(minR, r); maxR = max(maxR, r)
        }
        guard maxC >= 0 else { return nil }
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

    public mutating func reset() {
        last = nil
        lastColor = nil
    }
}

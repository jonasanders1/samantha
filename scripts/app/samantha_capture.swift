// samantha-capture: microphone + everything the Mac is playing, in sync, for echo cancellation.
//
// Builds a private aggregate device from the default input device and a Core Audio
// process tap of all system output (macOS 14.2+), and writes interleaved float32
// frames [mic, system] to stdout. The first line on stdout is a header:
//   SAMANTHA-CAPTURE <sample_rate>\n
// Python (samantha/capture.py) feeds the system channel to WebRTC's echo canceller as
// the reference, so videos, music and Samantha's own voice are removed from the mic.
//
// Needs the "System Audio Recording" permission (NSAudioCaptureUsageDescription in
// Samantha.app's Info.plist) and the microphone permission. Exits when stdout closes.
//
// Build: swiftc -O -o samantha-capture samantha_capture.swift

import AudioToolbox
import CoreAudio
import Foundation

func fail(_ msg: String, _ status: OSStatus = 0) -> Never {
    FileHandle.standardError.write("samantha-capture: \(msg)\(status != 0 ? " (OSStatus \(status))" : "")\n".data(using: .utf8)!)
    exit(1)
}

func getProp<T>(_ obj: AudioObjectID, _ selector: AudioObjectPropertySelector,
                _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal, _ value: inout T) -> OSStatus {
    var addr = AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<T>.size)
    return AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, &value)
}

func deviceUID(_ dev: AudioObjectID) -> String {
    var uid: CFString = "" as CFString
    let st = getProp(dev, kAudioDevicePropertyDeviceUID, kAudioObjectPropertyScopeGlobal, &uid)
    if st != 0 { fail("can't read the input device's UID", st) }
    return uid as String
}

// 1. Default microphone.
var inputDev = AudioObjectID(kAudioObjectUnknown)
var st = getProp(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice,
                 kAudioObjectPropertyScopeGlobal, &inputDev)
if st != 0 || inputDev == kAudioObjectUnknown { fail("no input device", st) }
let inputUID = deviceUID(inputDev)

// 2. Tap of all system output (nothing excluded: Samantha's own voice is echo too). Unmuted: playback is untouched.
let tapDesc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
tapDesc.uuid = UUID()
tapDesc.muteBehavior = .unmuted
tapDesc.isPrivate = true
tapDesc.name = "Samantha echo reference"
var tapID = AudioObjectID(kAudioObjectUnknown)
st = AudioHardwareCreateProcessTap(tapDesc, &tapID)
if st != 0 { fail("can't create the system audio tap (System Audio Recording permission?)", st) }

// 3. Private aggregate device: mic (clock master) + tap with drift compensation.
let aggDesc: [String: Any] = [
    kAudioAggregateDeviceNameKey: "Samantha capture",
    kAudioAggregateDeviceUIDKey: "local.samantha.capture." + UUID().uuidString,
    kAudioAggregateDeviceMainSubDeviceKey: inputUID,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceIsStackedKey: false,
    kAudioAggregateDeviceTapAutoStartKey: true,
    kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: inputUID]],
    kAudioAggregateDeviceTapListKey: [[kAudioSubTapDriftCompensationKey: true,
                                       kAudioSubTapUIDKey: tapDesc.uuid.uuidString]],
]
var aggID = AudioObjectID(kAudioObjectUnknown)
st = AudioHardwareCreateAggregateDevice(aggDesc as CFDictionary, &aggID)
if st != 0 { AudioHardwareDestroyProcessTap(tapID); fail("can't create the capture device", st) }

func cleanup() {
    AudioHardwareDestroyAggregateDevice(aggID)
    AudioHardwareDestroyProcessTap(tapID)
}
for sig in [SIGINT, SIGTERM, SIGPIPE, SIGHUP] {
    signal(sig) { _ in AudioHardwareDestroyAggregateDevice(aggID); AudioHardwareDestroyProcessTap(tapID); exit(0) }
}

var rate: Float64 = 0
_ = getProp(aggID, kAudioDevicePropertyNominalSampleRate, kAudioObjectPropertyScopeGlobal, &rate)
if rate <= 0 { rate = 48000 }
print("SAMANTHA-CAPTURE \(Int(rate))")
fflush(stdout)

// 4. IO proc: input buffers are the mic's stream(s) first, then the tap's. Mix each side to mono.
let out = FileHandle.standardOutput
var layoutLogged = false
var procID: AudioDeviceIOProcID?
st = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, nil) { _, inData, _, _, _ in
    let abl = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inData))
    guard abl.count >= 1 else { return }
    if !layoutLogged {
        layoutLogged = true
        let desc = abl.map { "\($0.mNumberChannels)ch/\($0.mDataByteSize)B" }.joined(separator: ", ")
        FileHandle.standardError.write("samantha-capture: buffers [\(desc)] at \(Int(rate)) Hz\n".data(using: .utf8)!)
    }
    let micBuf = abl[0]
    let sysBuf = abl.count > 1 ? abl[abl.count - 1] : nil
    let micCh = Int(max(micBuf.mNumberChannels, 1))
    let frames = Int(micBuf.mDataByteSize) / (4 * micCh)
    guard frames > 0, let micData = micBuf.mData?.assumingMemoryBound(to: Float.self) else { return }
    var sysData: UnsafeMutablePointer<Float>? = nil
    var sysCh = 1
    var sysFrames = 0
    if let s = sysBuf, let d = s.mData {
        sysCh = Int(max(s.mNumberChannels, 1))
        sysFrames = Int(s.mDataByteSize) / (4 * sysCh)
        sysData = d.assumingMemoryBound(to: Float.self)
    }
    var pcm = [Float](repeating: 0, count: frames * 2)
    for i in 0..<frames {
        pcm[2 * i] = micData[i * micCh]  // first mic channel
        if let sd = sysData, i < sysFrames {
            var acc: Float = 0
            for c in 0..<sysCh { acc += sd[i * sysCh + c] }
            pcm[2 * i + 1] = acc / Float(sysCh)
        }
    }
    pcm.withUnsafeBytes { raw in
        do { try out.write(contentsOf: Data(raw)) } catch { cleanup(); exit(0) }  // reader went away
    }
}
if st != 0 || procID == nil { cleanup(); fail("can't attach to the capture device", st) }
st = AudioDeviceStart(aggID, procID)
if st != 0 { cleanup(); fail("can't start capturing (microphone permission?)", st) }

// Stop when the parent closes our stdin (Samantha quit).
DispatchQueue.global().async {
    while FileHandle.standardInput.availableData.count > 0 {}
    AudioDeviceStop(aggID, procID)
    cleanup()
    exit(0)
}
dispatchMain()

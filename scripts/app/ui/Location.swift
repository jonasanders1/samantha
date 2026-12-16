// `Orbit --locate`: where the Mac is right now, once, from Location Services. Prints one line of JSON and exits.
// `Orbit --location-status`: only the permission state, without asking.
//
// Runs as Orbit.app's own main executable (python starts it, orbit/tools/location.py), so macOS files the request
// under Orbit (Bundle.main is Orbit.app with NSLocationWhenInUseUsageDescription) and Orbit shows up in
// System Settings > Privacy & Security > Location Services. One fix, then it stops: no tracking, nothing in the background.
//
// Output: {"status": "ok" | "off" | "denied" | "restricted" | "asked" | "timeout" | "error", ...}
// "ok" adds lat, lon, accuracy_m and, when the reverse geocoding works, street, area, city, region, country.
import CoreLocation
import Foundation

final class Locator: NSObject, CLLocationManagerDelegate {
    let manager = CLLocationManager()
    var best: CLLocation?
    var denied = false

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
    }

    func locationManager(_ m: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        for l in locations where l.horizontalAccuracy >= 0 {
            if best == nil || l.horizontalAccuracy < best!.horizontalAccuracy { best = l }
        }
    }

    func locationManager(_ m: CLLocationManager, didFailWithError error: Error) {
        if (error as? CLError)?.code == .denied { denied = true }  // locationUnknown is temporary: keep waiting
    }

    /// Runs the main run loop (where CoreLocation calls back) until `done` or `seconds` have passed.
    static func spin(_ seconds: Double, until done: () -> Bool) {
        let end = Date().addingTimeInterval(seconds)
        while !done() && Date() < end {
            RunLoop.main.run(mode: .default, before: min(end, Date().addingTimeInterval(0.1)))
        }
    }

    static func state(_ m: CLLocationManager) -> String {
        if !CLLocationManager.locationServicesEnabled() { return "off" }
        switch m.authorizationStatus {
        case .notDetermined: return "not_determined"
        case .restricted: return "restricted"
        case .denied: return "denied"
        default: return "allowed"  // authorizedAlways / authorizedWhenInUse
        }
    }

    static func emit(_ out: [String: Any]) -> Int32 {
        if let data = try? JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]),
           let s = String(data: data, encoding: .utf8) {
            print(s)
        }
        return 0
    }

    static func status() -> Int32 { emit(["status": state(Locator().manager)]) }

    static func run(fixSeconds: Double = 10, askSeconds: Double = 20) -> Int32 {
        let loc = Locator()
        var st = state(loc.manager)
        if st == "not_determined" {
            loc.manager.requestWhenInUseAuthorization()  // macOS shows its Allow prompt and lists Orbit
            spin(askSeconds) { state(loc.manager) != "not_determined" }
            st = state(loc.manager)
            if st == "not_determined" { return emit(["status": "asked"]) }
        }
        if st != "allowed" { return emit(["status": st]) }

        loc.manager.startUpdatingLocation()
        spin(fixSeconds) { loc.denied || (loc.best.map { $0.horizontalAccuracy <= 100 } ?? false) }
        loc.manager.stopUpdatingLocation()
        if loc.denied { return emit(["status": "denied"]) }
        guard let fix = loc.best else { return emit(["status": "timeout"]) }

        var out: [String: Any] = ["status": "ok", "lat": fix.coordinate.latitude, "lon": fix.coordinate.longitude,
                                  "accuracy_m": Int(fix.horizontalAccuracy.rounded())]
        var place: CLPlacemark?
        var geocoded = false
        CLGeocoder().reverseGeocodeLocation(fix) { marks, _ in place = marks?.first; geocoded = true }
        spin(8) { geocoded }
        if let p = place {
            let parts: [(String, String?)] = [("street", p.thoroughfare), ("area", p.subLocality), ("city", p.locality),
                                              ("region", p.administrativeArea), ("country", p.country)]
            for (k, v) in parts { if let v = v, !v.isEmpty { out[k] = v } }
        }
        return emit(out)
    }
}

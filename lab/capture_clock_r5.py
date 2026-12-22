"""Conservative relative-clock estimation from a signed, authorized time exchange.
No network request or clock setting is performed by this module.
"""
import math, re
from datetime import timedelta
from . import alert_r5 as E
from . import capture_r5 as C
def ms(a,b):return (E.timestamp(a)-E.timestamp(b)).total_seconds()*1000
def signed_time(scope,nonce,server_received,server_sent,signer):
    E.require(type(nonce) is str and re.fullmatch("[0-9a-f]{32}",nonce) and E.timestamp(server_received)<=E.timestamp(server_sent),"PROBE")
    return C.sig(dict(schema="QD_R5_CLOCK_PROBE_V1",scope=scope,nonce=nonce,server_received_utc=E.iso(server_received),server_sent_utc=E.iso(server_sent)),signer)
def estimate(scope,nonce,envelope,key,client_sent,client_received,monotonic_elapsed_ms,source_clock,drift_budget_ms=5,validity_seconds=60):
    """NTP-like interval; source offset must come from independent qualified UTC evidence.
    Validity is short and bounded; drift budget must be justified by operator evidence.
    This does not set either system clock. Use null clock for unqualified measurements.
    """
    c=C.clock_record(source_clock);E.require(c is not None,"SOURCE_CLOCK_UNQUALIFIED")
    b=C.checked(envelope,key)
    C.exact(b,{"schema","scope","nonce","server_received_utc","server_sent_utc"},"PROBE_SCHEMA")
    E.require((b["schema"],b["scope"],b["nonce"])==("QD_R5_CLOCK_PROBE_V1",scope,nonce),"PROBE_SCOPE")
    E.require(type(monotonic_elapsed_ms) in (int,float) and math.isfinite(monotonic_elapsed_ms) and 0<=monotonic_elapsed_ms<=5000,"MONOTONIC")
    E.require(type(drift_budget_ms) in (int,float) and math.isfinite(drift_budget_ms) and 0<=drift_budget_ms<=50 and type(validity_seconds) is int and 1<=validity_seconds<=60,"DRIFT_SCOPE")
    t1,t2=b["server_received_utc"],b["server_sent_utc"]
    for t in (t1,t2):E.require(E.timestamp(c["valid_from_utc"])<=E.timestamp(t)<=E.timestamp(c["valid_through_utc"]),"SOURCE_CLOCK_EXPIRED")
    wall=ms(client_received,client_sent);processing=ms(t2,t1)
    E.require(wall>=0 and processing>=0 and abs(wall-monotonic_elapsed_ms)<=2,"CLOCK_STEP")
    # Use the larger wall/monotonic elapsed time and charge the discrepancy.
    rtt=max(wall,monotonic_elapsed_ms)-processing
    E.require(rtt>=0,"INVALID_RTT")
    source_minus_win=(ms(t1,client_sent)+ms(t2,client_received))/2
    uncertainty=c["uncertainty_ms"]+rtt/2+abs(wall-monotonic_elapsed_ms)+drift_budget_ms+1
    E.require(uncertainty<=50,"CLOCK_UNCERTAIN")
    start=E.timestamp(client_received)
    # Bound the client window by the source record's validity, mapped using the estimated offset.
    end=min(start+timedelta(seconds=validity_seconds),
            E.timestamp(c["valid_through_utc"])-timedelta(milliseconds=source_minus_win+uncertainty))
    E.require(end>start,"CLOCK_VALIDITY")
    return dict(offset_ms=c["offset_ms"]-source_minus_win,uncertainty_ms=uncertainty,
                valid_from_utc=start.isoformat(),valid_through_utc=end.isoformat())

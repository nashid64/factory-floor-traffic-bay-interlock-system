import { useState, useEffect, useCallback } from 'react';

const API_BASE = (import.meta.env.VITE_API_BASE || 'http://localhost:8000/api').replace(/\/+$/, '');

const formatWaitTime = (waitSeconds) => {
  const totalSeconds = Math.max(0, Math.floor(waitSeconds));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;

  return [hours, minutes, seconds]
    .map((unit) => String(unit).padStart(2, '0'))
    .join(':');
};

export default function App() {
  const [junctions, setJunctions] = useState([]);
  const [selectedId, setSelectedId] = useState('junction-a');
  const [state, setState] = useState(null);
  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [bannerMsg, setBannerMsg] = useState('');

  // Filters & New Junction Form
  const [filterType, setFilterType] = useState('');
  const [filterDir, setFilterDir] = useState('');
  const [filterMode, setFilterMode] = useState('');
  const [newJId, setNewJId] = useState('');
  const [newJName, setNewJName] = useState('');
  const [seqCounter, setSeqCounter] = useState(1);
  const [clearDirection, setClearDirection] = useState('NORTH');

  const fetchJunctions = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/junctions`);
      if (!res.ok) throw new Error('Backend unreachable');
      const data = await res.json();
      setJunctions(data);
      setError('');
    } catch (err) {
      setError('Backend server offline or unreachable at http://127.0.0.1:8000');
    }
  }, []);

  const fetchLiveState = useCallback(async () => {
    if (!selectedId) return;
    try {
      const [stateRes, histRes] = await Promise.all([
        fetch(`${API_BASE}/junctions/${selectedId}`),
        fetch(`${API_BASE}/junctions/${selectedId}/history?${new URLSearchParams({
          ...(filterType && { event_type: filterType }),
          ...(filterDir && { direction: filterDir }),
          ...(filterMode && { mode: filterMode }),
        })}`)
      ]);
      if (!stateRes.ok) throw new Error('Failed to fetch junction state');
      setState(await stateRes.json());
      if (histRes.ok) setLogs(await histRes.json());
      setError('');
    } catch (err) {
      setError('Connection lost with backend server. Retrying...');
    }
  }, [selectedId, filterType, filterDir, filterMode]);

  useEffect(() => {
    fetchJunctions();
  }, [fetchJunctions]);

  useEffect(() => {
    fetchLiveState();
    const interval = setInterval(fetchLiveState, 1000);
    return () => clearInterval(interval);
  }, [fetchLiveState]);

  const sendTelemetry = async (eventType, direction, vehicleType, customId = null) => {
    setLoading(true);
    setBannerMsg('');
    const nextSeq = seqCounter;
    setSeqCounter((s) => s + 1);
    const vId = customId || `${vehicleType.slice(0, 3)}-${Math.floor(100 + Math.random() * 900)}`;

    try {
      const res = await fetch(`${API_BASE}/telemetry/events`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          event_id: `evt-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          junction_id: selectedId,
          event_type: eventType,
          direction,
          vehicle_id: vId,
          vehicle_type: vehicleType,
          sequence_no: nextSeq,
          timestamp: Date.now() / 1000,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Telemetry rejected');
      setBannerMsg(data.message);
      if (data.state) setState(data.state);
    } catch (err) {
      setBannerMsg(`Error: ${err.message}`);
    } finally {
      setLoading(false);
    }
  };

  const sendCommand = async (command, direction = null) => {
    setLoading(true);
    setBannerMsg('');
    try {
      const res = await fetch(`${API_BASE}/junctions/${selectedId}/commands`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command, direction }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Command rejected');
      setBannerMsg(data.message);
      if (data.state) setState(data.state);
    } catch (err) {
      setBannerMsg(`Rejected: ${err.message}`);
    } finally {
      setLoading(false);
    }
  };

  const simulateController = async (status) => {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/controller/ack`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ junction_id: selectedId, status }),
      });
      const data = await res.json();
      setBannerMsg(data.message);
      if (data.state) setState(data.state);
    } catch (err) {
      setBannerMsg(`Controller Error: ${err.message}`);
    } finally {
      setLoading(false);
    }
  };

  const runConcurrentStressTest = async () => {
    setLoading(true);
    setBannerMsg('Running 5 concurrent events (Truck + Emergency + Manual Override)...');
    const baseSeq = seqCounter;
    setSeqCounter((s) => s + 10);
    const now = Date.now() / 1000;
    const runId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const truckId = `TRK-STRESS-${runId}`;

    try {
      const requests = [
        fetch(`${API_BASE}/telemetry/events`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            event_id: `stress-${runId}-1`, junction_id: selectedId, event_type: 'VEHICLE_ARRIVED',
            direction: 'NORTH', vehicle_id: truckId, vehicle_type: 'TRUCK', sequence_no: baseSeq + 1, timestamp: now
          })
        }),
        fetch(`${API_BASE}/telemetry/events`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            event_id: `stress-${runId}-2`, junction_id: selectedId, event_type: 'VEHICLE_ARRIVED',
            direction: 'SOUTH', vehicle_id: `FRK-STRESS-${runId}`, vehicle_type: 'FORKLIFT', sequence_no: baseSeq + 2, timestamp: now
          })
        }),
        fetch(`${API_BASE}/junctions/${selectedId}/commands`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ command: 'MANUAL_GREEN_REQUEST', direction: 'NORTH' })
        }),
        fetch(`${API_BASE}/telemetry/events`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            event_id: `stress-${runId}-3`, junction_id: selectedId, event_type: 'VEHICLE_ARRIVED',
            direction: 'EAST', vehicle_id: `EMG-STRESS-${runId}`, vehicle_type: 'EMERGENCY', sequence_no: baseSeq + 3, timestamp: now
          })
        }),
        // Duplicate event_id to test idempotency under concurrency
        fetch(`${API_BASE}/telemetry/events`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            event_id: `stress-${runId}-1`, junction_id: selectedId, event_type: 'VEHICLE_ARRIVED',
            direction: 'NORTH', vehicle_id: truckId, vehicle_type: 'TRUCK', sequence_no: baseSeq + 1, timestamp: now
          })
        })
      ];

      const results = await Promise.allSettled(requests.map(async (request, index) => {
        const response = await request;
        const data = await response.json();
        const expectedEmergencyRejection = index === 2
          && response.status === 400
          && String(data.detail).includes('Active EMERGENCY');

        if (expectedEmergencyRejection) return data;
        if (!response.ok) throw new Error(data.detail || data.message || `Request ${index + 1} failed`);
        if (index === 4 && !data.duplicate) throw new Error('Duplicate event was not ignored');
        if (index !== 4 && data.accepted !== true) throw new Error(data.message || `Request ${index + 1} was rejected`);
        return data;
      }));

      const failures = results.flatMap((result, index) => (
        result.status === 'rejected'
          ? [`Request ${index + 1}: ${result.reason.message}`]
          : []
      ));

      await fetchLiveState();
      setBannerMsg(failures.length
        ? `Stress Test failed: ${failures.join('; ')}`
        : 'Stress Test completed: events accepted and duplicate ignored.');
    } catch (err) {
      setBannerMsg(`Stress Test error: ${err.message}`);
    } finally {
      setLoading(false);
    }
  };

  const handleCreateJunction = async (e) => {
    e.preventDefault();
    if (!newJId.trim() || !newJName.trim()) return;
    try {
      const res = await fetch(`${API_BASE}/junctions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ junction_id: newJId, name: newJName }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Could not create junction');
      await fetchJunctions();
      setSelectedId(data.junction_id);
      setNewJId('');
      setNewJName('');
      setBannerMsg(`Created ${data.name}`);
    } catch (err) {
      setBannerMsg(`Error: ${err.message}`);
    }
  };

  const signalColorClass = (color) => {
    if (color === 'GREEN') return 'bg-emerald-500 text-white';
    if (color === 'YELLOW') return 'bg-amber-400 text-slate-900';
    return 'bg-rose-600 text-white';
  };

  const modeBadgeClass = (mode) => {
    if (mode === 'EMERGENCY') return 'bg-rose-600 text-white';
    if (mode === 'DEGRADED') return 'bg-red-800 text-amber-200 border border-amber-400';
    if (mode === 'MANUAL') return 'bg-amber-500 text-slate-950';
    return 'bg-emerald-600 text-white';
  };

  return (
    <div className="min-h-screen bg-white text-black p-4 md:p-6 font-sans">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* Header */}
        <header className="flex flex-col md:flex-row md:items-center justify-between gap-4 bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
          <div>
            <h1 className="text-xl md:text-2xl font-bold text-cyan-800">
              CSI Smart Tech — Factory Floor Traffic & Bay Interlock
            </h1>
            <p className="text-xs text-slate-600">Industrial IoT Safety Interlock & Real-Time Signal Controller</p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <select
              value={selectedId}
              onChange={(e) => setSelectedId(e.target.value)}
              className="bg-white text-black border border-slate-300 rounded-lg px-3 py-2 text-sm font-medium"
            >
              {junctions.map((j) => (
                <option key={j.junction_id} value={j.junction_id}>
                  {j.name} ({j.junction_id})
                </option>
              ))}
            </select>
            {state && (
              <span className={`px-3 py-1.5 rounded-full text-xs font-bold tracking-wider ${modeBadgeClass(state.mode)}`}>
                MODE: {state.mode}
              </span>
            )}
          </div>
        </header>

        {/* Error / Status Banners */}
        {error && (
          <div className="bg-rose-50 border border-rose-300 text-rose-900 px-4 py-3 rounded-lg text-sm font-medium">
            ⚠️ {error}
          </div>
        )}
        {bannerMsg && (
          <div className="bg-slate-100 border border-black text-blue-950 font-bold italic px-4 py-2.5 rounded-lg text-sm flex justify-between items-center">
            <span> {bannerMsg}</span>
            <button onClick={() => setBannerMsg('')} className="text-slate-600 hover:text-black text-xs">✕</button>
          </div>
        )}

        {state && (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Left: Visual Intersection & Desired vs Actual */}
            <div className="lg:col-span-2 bg-white border border-slate-200 rounded-xl p-5 space-y-5 shadow-sm">
              <div className="flex flex-wrap justify-between items-center gap-2 border-b border-slate-200 pb-3">
                <div>
                  <h2 className="font-semibold text-lg">Live Intersection Telemetry</h2>
                  <p className="text-xs text-slate-600">
                    Phase: <span className="text-cyan-800 font-mono">{state.phase}</span> | Timer:{' '}
                    <span className="text-amber-700 font-bold">{state.phase_timer}s</span>
                  </p>
                </div>
                <div className="text-xs bg-slate-100 px-3 py-1.5 rounded-lg border border-slate-300">
                  PLC Controller:{' '}
                  <span className={state.controller_status === 'ONLINE' ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                    {state.controller_status}
                  </span>
                </div>
              </div>

              {/* 4-Way Crossroad Visual */}
              <div className="grid grid-cols-3 gap-3 max-w-md mx-auto py-2 items-center text-center">
                <div />
                {/* NORTH */}
                <div className="bg-slate-50 p-3 rounded-xl border border-slate-300">
                <div className="text-xs font-bold text-slate-700 mb-1">NORTH</div>
                  <div className={`w-12 h-12 mx-auto rounded-full flex items-center justify-center font-bold text-xs ${signalColorClass(state.actual_signals.NORTH)}`}>
                    {state.actual_signals.NORTH}
                  </div>
                  <div className="text-xs text-slate-600 mt-1">Desired: {state.desired_signals.NORTH}</div>
                  <div className="mt-1 text-xs font-semibold text-cyan-800">Queue: {state.queue_counts.NORTH}</div>
                </div>
                <div />

                {/* WEST */}
                <div className="bg-slate-50 p-3 rounded-xl border border-slate-300">
                  <div className="text-xs font-bold text-slate-700 mb-1">WEST</div>
                  <div className={`w-12 h-12 mx-auto rounded-full flex items-center justify-center font-bold text-xs ${signalColorClass(state.actual_signals.WEST)}`}>
                    {state.actual_signals.WEST}
                  </div>
                  <div className="text-xs text-slate-600 mt-1">Desired: {state.desired_signals.WEST}</div>
                  <div className="mt-1 text-xs font-semibold text-cyan-800">Queue: {state.queue_counts.WEST}</div>
                </div>

                {/* CENTER INTERLOCK BOX */}
                <div className="bg-slate-100 border-2 border-dashed border-slate-300 p-3 rounded-xl flex flex-col items-center justify-center h-28">
                  <span className="text-xs uppercase tracking-widest text-slate-600">Interlock Core</span>
                  <span className="text-sm font-bold text-amber-700 mt-1">{state.phase_timer}s</span>
                  <span className="text-xs font-semibold text-slate-700 mt-1">{state.phase}</span>
                </div>

                {/* EAST */}
                <div className="bg-slate-50 p-3 rounded-xl border border-slate-300">
                  <div className="text-xs font-bold text-slate-700 mb-1">EAST</div>
                  <div className={`w-12 h-12 mx-auto rounded-full flex items-center justify-center font-bold text-xs ${signalColorClass(state.actual_signals.EAST)}`}>
                    {state.actual_signals.EAST}
                  </div>
                  <div className="text-xs text-slate-600 mt-1">Desired: {state.desired_signals.EAST}</div>
                  <div className="mt-1 text-xs font-semibold text-cyan-800">Queue: {state.queue_counts.EAST}</div>
                </div>

                <div />
                {/* SOUTH */}
                <div className="bg-slate-50 p-3 rounded-xl border border-slate-300">
                  <div className="text-xs font-bold text-slate-700 mb-1">SOUTH</div>
                  <div className={`w-12 h-12 mx-auto rounded-full flex items-center justify-center font-bold text-xs ${signalColorClass(state.actual_signals.SOUTH)}`}>
                    {state.actual_signals.SOUTH}
                  </div>
                  <div className="text-xs text-slate-600 mt-1">Desired: {state.desired_signals.SOUTH}</div>
                  <div className="mt-1 text-xs font-semibold text-cyan-800">Queue: {state.queue_counts.SOUTH}</div>
                </div>
                <div />
              </div>

              {/* Active Queue Details */}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2 pt-2 border-t border-slate-200">
                {['NORTH', 'SOUTH', 'EAST', 'WEST'].map((dir) => (
                  <div key={dir} className="bg-slate-50 p-2.5 rounded-lg border border-slate-200">
                    <div className="flex justify-between items-center mb-1.5">
                      <span className="text-xs font-bold text-slate-800">{dir}</span>
                      <button
                        disabled={loading || state.queue_counts[dir] === 0}
                        onClick={() => sendTelemetry('VEHICLE_CLEARED', dir, 'TRUCK')}
                        className="text-xs font-bold bg-emerald-600 hover:bg-emerald-700 disabled:bg-emerald-600 px-3 py-1.5 rounded-md border border-emerald-800 text-white transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-600"
                      >
                        Clear 1
                      </button>
                    </div>
                    <div className="space-y-1 max-h-24 overflow-y-auto text-xs">
                      {state.queues[dir].length === 0 ? (
                        <span className="text-xs text-slate-500">Empty</span>
                      ) : (
                        state.queues[dir].map((v) => (
                          <div key={v.vehicle_id} className="flex justify-between bg-white px-1.5 py-0.5 rounded">
                            <span className={v.vehicle_type === 'EMERGENCY' ? 'text-rose-700 font-bold' : 'text-slate-800'}>
                              {v.vehicle_type.slice(0, 4)}
                            </span>
                            <span className="text-slate-600">{formatWaitTime(v.wait_sec)}</span>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Right: Operator Control & Stress Test Panel */}
            <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-5 shadow-sm">
              <h2 className="font-semibold text-lg border-b border-slate-200 pb-2">Operator Simulation Panel</h2>

              {/* Stress Test Button */}
              <button
                disabled={loading}
                onClick={runConcurrentStressTest}
                className="w-full py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 disabled:bg-indigo-600 text-white rounded-lg font-bold text-sm border border-indigo-800"
              >
                Concurrent Stress Test (5 Events)
              </button>

              {/* Vehicle Arrivals */}
              <div className="space-y-2">
                <div className="text-xs font-semibold text-slate-700 uppercase">1. Inject Vehicle Telemetry</div>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <button disabled={loading} onClick={() => sendTelemetry('VEHICLE_ARRIVED', 'NORTH', 'TRUCK')} className="bg-slate-100 hover:bg-slate-200 p-2 rounded-lg border border-slate-300">
                    + Truck (North)
                  </button>
                  <button disabled={loading} onClick={() => sendTelemetry('VEHICLE_ARRIVED', 'EAST', 'FORKLIFT')} className="bg-slate-100 hover:bg-slate-200 p-2 rounded-lg border border-slate-300">
                    + Forklift (East)
                  </button>
                  <button disabled={loading} onClick={() => sendTelemetry('VEHICLE_ARRIVED', 'SOUTH', 'EMPLOYEE_VEHICLE')} className="bg-slate-100 hover:bg-slate-200 p-2 rounded-lg border border-slate-300">
                    + Car (South)
                  </button>
                  <button disabled={loading} onClick={() => sendTelemetry('VEHICLE_ARRIVED', 'WEST', 'EMERGENCY')} className="bg-red-600 hover:bg-red-700 text-white p-2 rounded-lg border border-red-800 font-bold">
                    🚨 Emergency (West)
                  </button>
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-xs font-semibold text-slate-700 uppercase">Clear Vehicle from Queue</div>
                <div className="flex gap-2">
                  <select
                    value={clearDirection}
                    onChange={(e) => setClearDirection(e.target.value)}
                    className="min-w-0 flex-1 bg-white text-black border border-slate-300 rounded-lg px-2 py-2 text-xs"
                  >
                    {['NORTH', 'SOUTH', 'EAST', 'WEST'].map((direction) => (
                      <option key={direction} value={direction}>
                        {direction} ({state.queue_counts[direction]})
                      </option>
                    ))}
                  </select>
                  <button
                    disabled={loading || state.queue_counts[clearDirection] === 0}
                    onClick={() => sendTelemetry('VEHICLE_CLEARED', clearDirection, 'TRUCK')}
                    className="bg-slate-100 hover:bg-slate-200 disabled:bg-slate-100 text-black border border-slate-300 px-3 py-2 rounded-lg text-xs font-bold"
                  >
                    Clear Vehicle
                  </button>
                </div>
              </div>

              {/* Manual Override Commands */}
              <div className="space-y-2">
                <div className="text-xs font-semibold text-slate-700 uppercase">2. Operator Intent Commands</div>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <button disabled={loading} onClick={() => sendCommand('MANUAL_GREEN_REQUEST', 'NORTH')} className="bg-amber-500 hover:bg-amber-600 disabled:bg-amber-500 text-black border border-amber-700 p-2 rounded-lg">
                    Manual Green (NS)
                  </button>
                  <button disabled={loading} onClick={() => sendCommand('MANUAL_GREEN_REQUEST', 'EAST')} className="bg-amber-500 hover:bg-amber-600 disabled:bg-amber-500 text-black border border-amber-700 p-2 rounded-lg">
                    Manual Green (EW)
                  </button>
                  <button disabled={loading} onClick={() => sendCommand('RETURN_TO_AUTOMATIC')} className="col-span-2 bg-cyan-600 hover:bg-cyan-700 disabled:bg-cyan-600 text-white border border-cyan-800 p-2 rounded-lg font-medium">
                    Return to Automatic Mode
                  </button>
                </div>
              </div>

              {/* Controller Fault Simulation */}
              <div className="space-y-2">
                <div className="text-xs font-semibold text-slate-700 uppercase">3. PLC Hardware Simulation</div>
                <div className="grid grid-cols-3 gap-2 text-xs">
                  <button disabled={loading} onClick={() => simulateController('ACK')} className="bg-emerald-600 hover:bg-emerald-700 disabled:bg-emerald-600 text-white border border-emerald-800 p-2 rounded-lg">
                    PLC ACK
                  </button>
                  <button disabled={loading} onClick={() => simulateController('NACK')} className="bg-rose-600 hover:bg-rose-700 disabled:bg-rose-600 text-white border border-rose-800 p-2 rounded-lg">
                    PLC NACK
                  </button>
                  <button disabled={loading} onClick={() => simulateController('OFFLINE')} className="bg-slate-700 hover:bg-slate-800 disabled:bg-slate-700 text-white border border-slate-900 p-2 rounded-lg">
                    PLC Offline
                  </button>
                  <button disabled={loading} onClick={() => simulateController('DELAYED_ACK')} className="bg-amber-500 hover:bg-amber-600 disabled:bg-amber-500 text-black border border-amber-700 p-2 rounded-lg">
                    Delayed ACK (5s)
                  </button>
                  <button disabled={loading} onClick={() => sendCommand('RESET_FAULT')} className="bg-slate-600 hover:bg-slate-700 disabled:bg-slate-600 text-white border border-slate-800 p-2 rounded-lg">
                    Reset Fault
                  </button>
                </div>
              </div>

              {/* Dynamic Junction Creation */}
              <form onSubmit={handleCreateJunction} className="pt-3 border-t border-slate-200 space-y-2">
                <div className="text-xs font-semibold text-slate-700 uppercase">4. Add New Junction</div>
                <div className="flex gap-2">
                  <input
                    type="text"
                    placeholder="ID (e.g. junction-b)"
                    value={newJId}
                    onChange={(e) => setNewJId(e.target.value)}
                    className="w-1/2 bg-white text-black placeholder:text-slate-500 border border-slate-300 rounded px-2.5 py-1.5 text-xs"
                  />
                  <input
                    type="text"
                    placeholder="Name (Junction B)"
                    value={newJName}
                    onChange={(e) => setNewJName(e.target.value)}
                    className="w-1/2 bg-white text-black placeholder:text-slate-500 border border-slate-300 rounded px-2.5 py-1.5 text-xs"
                  />
                </div>
                <button type="submit" className="w-full bg-slate-100 hover:bg-slate-200 text-xs py-1.5 rounded border border-slate-300">
                  + Create Junction
                </button>
              </form>
            </div>
          </div>
        )}

        {/* Filterable Immutable Audit Log */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-4 shadow-sm">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <h2 className="font-semibold text-lg">Immutable Audit & Event History</h2>
            <div className="flex flex-wrap gap-2 text-xs">
              <select value={filterType} onChange={(e) => setFilterType(e.target.value)} className="bg-white text-black border border-slate-300 rounded px-2.5 py-1.5">
                <option value="">All Event Types</option>
                <option value="PHASE_TRANSITION">PHASE_TRANSITION</option>
                <option value="VEHICLE_ARRIVED">VEHICLE_ARRIVED</option>
                <option value="VEHICLE_CLEARED">VEHICLE_CLEARED</option>
                <option value="EMERGENCY_PREEMPTION">EMERGENCY_PREEMPTION</option>
                <option value="MANUAL_OVERRIDE">MANUAL_OVERRIDE</option>
                <option value="CONTROLLER_SIM">CONTROLLER_SIM</option>
              </select>
              <select value={filterDir} onChange={(e) => setFilterDir(e.target.value)} className="bg-white text-black border border-slate-300 rounded px-2.5 py-1.5">
                <option value="">All Directions</option>
                <option value="NORTH">NORTH</option>
                <option value="SOUTH">SOUTH</option>
                <option value="EAST">EAST</option>
                <option value="WEST">WEST</option>
              </select>
              <select value={filterMode} onChange={(e) => setFilterMode(e.target.value)} className="bg-white text-black border border-slate-300 rounded px-2.5 py-1.5">
                <option value="">All Modes</option>
                <option value="AUTOMATIC">AUTOMATIC</option>
                <option value="MANUAL">MANUAL</option>
                <option value="EMERGENCY">EMERGENCY</option>
                <option value="DEGRADED">DEGRADED</option>
              </select>
            </div>
          </div>

          <div className="overflow-x-auto max-h-72 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 text-slate-700 uppercase border-b border-slate-200">
                <tr>
                  <th className="py-2 px-3">Time</th>
                  <th className="py-2 px-3">Event</th>
                  <th className="py-2 px-3">Direction</th>
                  <th className="py-2 px-3">Mode</th>
                  <th className="py-2 px-3">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {logs.map((log) => (
                  <tr key={log.id} className="hover:bg-slate-50">
                    <td className="py-2 px-3 font-mono text-slate-600">
                      {new Date(log.timestamp * 1000).toLocaleTimeString()}
                    </td>
                    <td className="py-2 px-3 font-semibold text-cyan-800">{log.event_type}</td>
                    <td className="py-2 px-3">{log.direction}</td>
                    <td className="py-2 px-3">{log.mode}</td>
                    <td className="py-2 px-3 text-slate-800">{log.details}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}

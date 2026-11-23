const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const wasm = new WebAssembly.Module(readFileSync(process.argv[2]));
const referenceCalibration = process.argv[3] === '--scheduler-calibration';
const targets = [0,referenceCalibration ? 145 : 147,80,130,70,128,130,120,90,128,80];
const sources = ['manual','app','emergency','scheduled'];
let caseCount = 0;

function simulate(slot, source, edge, options = {}) {
  const target = targets[slot];
  const limit = slot === 2 || slot === 10 ? 10 : 7;
  const writes = [], wiggles = [], gates = [];
  let hw, lastWait = 0, returnedAt = null, reachedTarget = false, levelObserved = false;
  let previousAngle = 180, edgeAt = null, postWiggleStart = null;
  function signal(now) {
    hw.pulse();
    if (edgeAt === null) edgeAt = now;
  }
  const env = {
    recordWrite(channel, angle, now, monitor, hold) {
      assert.equal(hold, 1, 'every movement must be covered by the persisted hold');
      if (channel === 1) {
        gates.push([angle,now]);
        if (angle === 90) assert.notEqual(edgeAt, null, 'opened the gate before observing a drop');
        return;
      }
      assert.equal(monitor, 1, 'sensor disabled during release motion');
      writes.push([angle,now]);
      if (reachedTarget && returnedAt === null && angle === 180) returnedAt = now;
      if (returnedAt !== null && angle === 165 && previousAngle === 180) {
        assert.equal(edgeAt, null, 'another excursion started after observing a drop');
        wiggles.push(now);
      }
      if (wiggles.length === limit && previousAngle === 165 && angle === 180)
        postWiggleStart = now + 80; // End of the last calibrated 80 ms return dwell.
      if (angle === target) reachedTarget = true;
      if (edge === 'stroke' && writes.length === 3) signal(now);
      if (edge === 'return' && reachedTarget && angle === target + 1) signal(now);
      previousAngle = angle;
    },
    ldrLevel(monitor) {
      if (edge === 'already-active') return 1;
      if (edge === 'active-on-arm' && monitor) return 1;
      if (edge === 'wiggle-level' && wiggles.length === 1 && !levelObserved) {
        levelObserved = true;
        edgeAt = lastWait;
        return 1; // One sampled active level, with the ISR pulse deliberately omitted.
      }
      return 0;
    },
    waitElapsed(now, ms, monitor) {
      if (!monitor) return;
      lastWait = now;
      if (edgeAt !== null) return;
      if (edge === 'wiggle-out' && wiggles.length === 1 && previousAngle === 165) signal(now);
      if (edge === 'wiggle-back' && wiggles.length === 1 && previousAngle === 180) signal(now);
      if (edge === 'last-wiggle' && wiggles.length === limit) signal(now);
      if (edge === 'late' && returnedAt !== null && now - returnedAt >= 2500) signal(now);
      if (postWiggleStart !== null) {
        if (edge === 'post-wiggle-boundary' && now >= postWiggleStart + 3000) signal(now);
        if (edge === 'after-deadline' && now >= postWiggleStart + 3001) signal(now);
      }
    },
  };
  hw = new WebAssembly.Instance(wasm, {env}).exports;
  const {paused = false, nvs = true, online = true, quantity = 1} = options;
  hw.init(slot, Number(paused), Number(nvs));
  const ok = hw.run(slot, source, quantity, Number(online));
  assert.equal(hw.armed(), 0);
  if (paused || !nvs || (source === 3 && !online)) {
    assert.equal(ok, 0);
    assert.equal(writes.length, 0);
    assert.equal(gates.length, 0);
    assert.equal(hw.stock(slot), 10);
    return;
  }
  if (edge === 'already-active' || edge === 'active-on-arm') {
    assert.equal(ok, 0);
    assert.equal(writes.length, 0);
    assert.equal(gates.filter(([angle]) => angle === 90).length, 0);
    assert.equal(hw.outcome(), 3);
    assert.equal(hw.quantity(), 0);
    assert.equal(hw.paused(), 1);
    return;
  }
  // The source code's actual smooth ramp is executed one degree at a time.
  const ramp = [];
  for (let deg = 180; deg >= target; --deg) ramp.push(deg);
  for (let deg = target; deg <= 180; ++deg) ramp.push(deg);
  assert.deepEqual(writes.slice(0,ramp.length).map(row => row[0]), ramp,
                   'first release/return does not match physical calibration');
  if (referenceCalibration) {
    const outboundSteps = 181 - target;
    for (let i = 1; i < ramp.length; ++i) {
      const dwell = i === outboundSteps ? 203 : 3; // 3 ms per degree and 200 ms at target.
      assert.equal(writes[i][1] - writes[i-1][1], dwell, 'calibrated stroke timing changed');
    }
  }
  assert.notEqual(returnedAt, null);
  assert.equal(hw.slotAtRelease(),slot);
  const count = {silent:limit, stroke:0, return:0, 'wiggle-out':1, 'wiggle-back':1,
                 'wiggle-level':1, 'last-wiggle':limit, late:limit,
                 'post-wiggle-boundary':limit, 'after-deadline':limit}[edge];
  assert.equal(wiggles.length, count, 'incorrect number of vibration cycles');
  const post = writes.slice(ramp.length);
  if (referenceCalibration) {
    assert.ok(post.length > 0, 'missing explicit return-to-rest write');
    assert.equal(post[post.length-1][0], 180, 'the final servo command must park at 180 degrees');
    if (edge === 'wiggle-out' || edge === 'wiggle-level') {
      const gateOpen = gates.find(([angle]) => angle === 90);
      assert.equal(gateOpen[1], edgeAt, 'unexpected delay after parking on an early drop');
    }
  }
  const required = [];
  for (let i = 0; i < count; ++i) required.push(165,180);
  // An extra redundant write of the existing rest angle has no physical travel.
  let position = 180;
  const travel = post.filter(([next]) => {
    if (next === position) return false;
    position = next;
    return true;
  });
  assert.deepEqual(travel.map(row => row[0]), required, 'unauthorized travel or extra full stroke');
  for (let i = 1; i < travel.length; ++i)
    assert.equal(travel[i][1] - travel[i-1][1], 80, 'wrong vibration interval');
  if (referenceCalibration && ['silent','post-wiggle-boundary','after-deadline'].includes(edge))
    assert.equal(lastWait - postWiggleStart, 3000, 'expected a full 3-second window after the last wiggle');
  else if (edge === 'silent')
    assert.equal(lastWait - returnedAt, 3003, 'expected a 3-second window after the release stroke');
  assert.equal(previousAngle,180);
  const countConfirmed = edge === 'silent' || edge === 'after-deadline' ? 0 : 1;
  assert.equal(ok, countConfirmed);
  assert.equal(gates.filter(([angle]) => angle === 90).length, countConfirmed);
  assert.equal(gates[gates.length - 1][0], 180);
  assert.equal(hw.quantity(), countConfirmed);
  assert.equal(hw.verified(), countConfirmed);
  assert.equal(hw.paused(), 1 - countConfirmed);
  assert.equal(hw.stock(slot), 10 - countConfirmed);
  assert.equal(hw.outcome(), countConfirmed ? 1 : 2);
  if (!countConfirmed) {
    if (edge === 'after-deadline') hw.pulse(); // A later edge after disarming cannot confirm the cycle.
    const previousWrites = writes.length, previousGates = gates.length;
    assert.equal(hw.run(slot, (source+1)%4, 1, 1), 0, 'another input bypassed the inspection hold');
    assert.equal(writes.length, previousWrites);
    assert.equal(gates.length, previousGates);
  }
}

function check(slot,source,edge,options) {
  try { simulate(slot,source,edge,options); }
  catch (err) { err.message = 'C'+slot+' '+sources[source]+' '+edge+': '+err.message; throw err; }
  ++caseCount;
}
for (const slot of [2,1,3,4,5,6,7,8,9,10]) {
  for (let src = 0; src < sources.length; ++src) {
    for (const edge of ['silent','stroke','return','wiggle-out','wiggle-back','wiggle-level',
                        'last-wiggle','late','already-active','active-on-arm'])
      check(slot,src,edge);
    if (referenceCalibration) {
      check(slot,src,'post-wiggle-boundary');
      check(slot,src,'after-deadline');
    }
    check(slot,src,'silent',{paused:true});
    check(slot,src,'silent',{nvs:false});
  }
  check(slot,3,'silent',{online:false});
  check(slot,0,'silent',{quantity:3});
}
console.log(caseCount+' calibrated motion scenarios passed');

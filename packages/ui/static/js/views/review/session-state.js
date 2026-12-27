export function createSession(cards = [], { practice = false, startedAt = Date.now() } = {}) {
  return {
    queue: cards.map((card) => ({ ...card })),
    index: 0,
    revealed: false,
    shownAt: 0,
    startedAt,
    reviewedCount: 0,
    againCount: 0,
    missedMap: new Map(),
    lastAction: null,
    phase: 'idle',
    practice: Boolean(practice),
  };
}

export function createPracticeMissedSession(missed = [], { startedAt = Date.now() } = {}) {
  return createSession(
    missed.map((card) => ({ ...card, _relearning: true })),
    { practice: true, startedAt },
  );
}

export function getCurrentCard(session) {
  return session.queue[session.index] || null;
}

export function getRemainingCount(session) {
  return Math.max(0, session.queue.length - session.index);
}

export function isSessionComplete(session) {
  return session.index >= session.queue.length;
}

export function finalizePendingRequeue(session) {
  if (session.phase !== 'requeue_pause') return false;
  session.phase = 'idle';
  session.index += 1;
  return true;
}

export function requeueMissedCard(
  session,
  card,
  response,
  queueIndex,
  remainingBeforeRequeue,
  prevMissedHadCard,
) {
  session.againCount += 1;
  if (!prevMissedHadCard) session.missedMap.set(card.card_id, { ...card });
  const offset = remainingBeforeRequeue < 3 ? remainingBeforeRequeue : Math.min(remainingBeforeRequeue, 4);
  const requeuedAt = queueIndex + 1 + offset;
  const requeuedCard = session.practice
    ? { ...card, _relearning: true }
    : {
      ...card,
      _relearning: true,
      stage: response?.stage || 'learning',
      lapses: response?.lapses != null ? response.lapses : ((card.lapses || 0) + 1),
      leech: response?.leech != null ? response.leech : Boolean(card.leech),
      preview: response?.preview || card.preview,
    };
  session.queue.splice(requeuedAt, 0, requeuedCard);
  return requeuedAt;
}

export function recordLastAction(session, card, response, meta) {
  const base = { card: { ...card }, ...meta };
  session.lastAction = session.practice
    ? { practice: true, ...base }
    : (response?.review_id ? { practice: false, reviewId: response.review_id, ...base } : null);
  return session.lastAction;
}

export function applyGradeTransition(session, rating, response = null) {
  const card = session.queue[session.index];
  if (!card) return { applied: false, needsRequeuePause: false };

  const queueIndex = session.index;
  const prevMissedHadCard = session.missedMap.has(card.card_id);
  const remainingBeforeRequeue = session.queue.length - (queueIndex + 1);
  let wasRequeued = false;
  let requeuedAt = -1;

  session.reviewedCount += 1;
  if (rating === 'again') {
    requeuedAt = requeueMissedCard(
      session,
      card,
      response,
      queueIndex,
      remainingBeforeRequeue,
      prevMissedHadCard,
    );
    wasRequeued = true;
  }
  recordLastAction(session, card, response, {
    queueIndex,
    wasRequeued,
    requeuedAt,
    rating,
    prevMissedHadCard,
  });

  if (rating === 'again' && remainingBeforeRequeue === 0) {
    session.phase = 'requeue_pause';
    return { applied: true, needsRequeuePause: true, queueIndex, wasRequeued, requeuedAt };
  }
  session.phase = 'idle';
  session.index += 1;
  return { applied: true, needsRequeuePause: false, queueIndex, wasRequeued, requeuedAt };
}

export function applyUndoTransition(session, action, restored = null) {
  if (!action) return false;
  if (action.wasRequeued && action.requeuedAt >= 0 && action.requeuedAt < session.queue.length) {
    const candidate = session.queue[action.requeuedAt];
    if (candidate?.card_id === action.card.card_id && candidate._relearning) {
      session.queue.splice(action.requeuedAt, 1);
    }
  }
  if (restored) {
    const restoredCard = { ...restored, _relearning: Boolean(action.card._relearning) };
    const hadRestoredContext = Boolean(restoredCard.context);
    if (!hadRestoredContext && action.card.context) {
      restoredCard.context = action.card.context;
    }
    const restoredRunsMissing = !Array.isArray(restoredCard.context_runs) || !restoredCard.context_runs.length;
    const canKeepActionRuns = !hadRestoredContext || restoredCard.context === action.card.context;
    if (restoredRunsMissing && canKeepActionRuns && Array.isArray(action.card.context_runs) && action.card.context_runs.length) {
      restoredCard.context_runs = action.card.context_runs;
    }
    session.queue[action.queueIndex] = restoredCard;
  } else {
    session.queue[action.queueIndex] = { ...action.card };
  }
  session.index = action.queueIndex;
  session.reviewedCount = Math.max(0, session.reviewedCount - 1);
  if (action.rating === 'again') {
    session.againCount = Math.max(0, session.againCount - 1);
    if (!action.prevMissedHadCard) session.missedMap.delete(action.card.card_id);
  }
  session.lastAction = null;
  session.phase = 'idle';
  return true;
}

export function remainingDueCount(status) {
  return Math.max(0, Number(status?.due || 0) + Number(status?.new_ready || 0));
}

export function buildSummaryMetrics(session, { now = Date.now(), status = null } = {}) {
  const reviewed = session.reviewedCount;
  const accuracy = reviewed > 0 ? Math.round(((reviewed - session.againCount) / reviewed) * 100) : 100;
  const elapsedMs = Math.max(0, now - session.startedAt);
  const missed = [...session.missedMap.values()];
  const remaining = !session.practice ? remainingDueCount(status) : 0;
  return {
    reviewed,
    accuracy,
    elapsedMs,
    missed,
    practice: session.practice,
    remaining,
  };
}

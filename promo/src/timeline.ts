// Scaletta: 38 s a 30 fps. Un battito a 120 BPM = 15 fotogrammi: ogni scena inizia su un battito.
export const FPS = 30;
export const S = { hook: 0, enter: 90, cash: 210, merchant: 360, overview: 540, budget: 720, bills: 870, end: 1020, total: 1140 };

/** momenti chiave dentro le scene (fotogrammi assoluti) */
export const EV = {
  // 3. contanti sul telefono
  cashTapInput: 224, cashTypeA: 232, cashTypeB: 264, cashTapBtn: 274, cashAdded: 281, cashOnMac: 320,
  // 4. esercente
  mClickName: 382, mTypeA: 386, mTypeB: 416, mClickSel: 426, mClickOpt: 442, mClickSave: 458, mToMov: 465, mCascadeA: 480, mCascadeB: 526,
  // 5. panoramica
  oCountA: 548, oCountB: 600, oPhone: 606, oForecast: 664,
  // 6. budget
  bFill1A: 744, bFill1B: 780, bFill2A: 804, bFill2B: 838,
  // 7. ricorrenze e avviso
  rRows: 884, rNotif: 946,
};

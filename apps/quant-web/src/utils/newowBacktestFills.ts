import type { BarData, KlineBarWindow, KlineMarker } from '../types/market.ts'

export type NewowFillStrategy = 'trend' | 'oscillation'
type NewowFillFrequency = '15m' | '30m' | '60m'

export interface NewowFillRun {
  product: string
  strategy: NewowFillStrategy
  frequency: NewowFillFrequency
  formulaVersion: string
  runId: string
  resultDigest: string
  since: string
  through: string
  contracts: readonly string[]
}

const jm = {
  product: 'jm', since: '2023-01-01', through: '2026-12-02',
  contracts: ['JM2305', 'JM2309', 'JM2401', 'JM2405', 'JM2409', 'JM2501',
    'JM2505', 'JM2509', 'JM2601', 'JM2605', 'JM2609', 'JM2701'],
}
const trend = { ...jm, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const oscillation = { ...jm, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const ironOre = {
  product: 'i', since: '2023-01-01', through: '2026-12-02',
  contracts: ['I2305', 'I2309', 'I2401', 'I2405', 'I2409', 'I2501',
    'I2505', 'I2509', 'I2601', 'I2605', 'I2609', 'I2701'],
}
const ironOreTrend = { ...ironOre, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const ironOreOscillation = { ...ironOre, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const coke = {
  product: 'j', since: '2023-01-01', through: '2026-12-02',
  contracts: ['J2305', 'J2309', 'J2401', 'J2405', 'J2409', 'J2501',
    'J2505', 'J2509', 'J2601', 'J2605', 'J2609', 'J2701'],
}
const cokeTrend = { ...coke, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const cokeOscillation = { ...coke, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const pHistory = {
  product: 'p', since: '2023-01-01', through: '2026-12-02',
  contracts: ['P2305', 'P2309', 'P2401', 'P2405', 'P2409', 'P2501',
    'P2505', 'P2509', 'P2601', 'P2605', 'P2609', 'P2701'],
}
const pTrend = { ...pHistory, strategy: 'trend', formulaVersion: 'newow_trend_band_page_v3' } as const
const pOscillation = { ...pHistory, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const siHistory = {
  product: 'si', since: '2023-01-01', through: '2026-12-02',
  contracts: ['SI2308', 'SI2309', 'SI2310', 'SI2311', 'SI2401', 'SI2312',
    'SI2402', 'SI2403', 'SI2404', 'SI2405', 'SI2406', 'SI2407',
    'SI2409', 'SI2411', 'SI2412', 'SI2501', 'SI2502', 'SI2503',
    'SI2505', 'SI2506', 'SI2507', 'SI2509', 'SI2511', 'SI2601',
    'SI2605', 'SI2609', 'SI2611', 'SI2612', 'SI2701'],
}
const siOscillation = { ...siHistory, strategy: 'oscillation', formulaVersion: 'newow_oscillation_trueup_kernel111_v1' } as const

const plHistory = {
  product: 'pl', through: '2026-12-02',
  contracts: ['PL2601', 'PL2603', 'PL2604', 'PL2605', 'PL2607', 'PL2609', 'PL2611', 'PL2612', 'PL2701'],
}

const prHistory = {
  product: 'pr', through: '2026-12-02',
  contracts: ['PR2503', 'PR2505', 'PR2506', 'PR2507', 'PR2509', 'PR2510', 'PR2511', 'PR2512', 'PR2601',
    'PR2603', 'PR2605', 'PR2606', 'PR2607', 'PR2609', 'PR2610', 'PR2611', 'PR2612', 'PR2701'],
}

const pxHistory = {
  product: 'px', through: '2026-12-02',
  contracts: ['PX2405', 'PX2409', 'PX2501', 'PX2505', 'PX2509', 'PX2511', 'PX2601', 'PX2603', 'PX2605',
    'PX2607', 'PX2610', 'PX2609', 'PX2611', 'PX2612', 'PX2701'],
}

const shHistory = {
  product: 'sh', through: '2026-12-02',
  contracts: ['SH2405', 'SH2409', 'SH2501', 'SH2505', 'SH2509', 'SH2601', 'SH2603', 'SH2605', 'SH2607',
    'SH2609', 'SH2611', 'SH2701'],
}

const lcHistory = {
  product: 'lc', through: '2026-12-02',
  contracts: ['LC2401', 'LC2407', 'LC2411', 'LC2501', 'LC2505', 'LC2507', 'LC2509', 'LC2511', 'LC2601',
    'LC2605', 'LC2609', 'LC2701'],
}

const psHistory = {
  product: 'ps', through: '2026-12-02',
  contracts: ['PS2506', 'PS2507', 'PS2508', 'PS2509', 'PS2511', 'PS2601', 'PS2605', 'PS2606', 'PS2609',
    'PS2611', 'PS2612', 'PS2701'],
}

const aoHistory = {
  product: 'ao', through: '2026-12-02',
  contracts: ['AO2311', 'AO2312', 'AO2401', 'AO2402', 'AO2403', 'AO2404', 'AO2405', 'AO2406', 'AO2407',
    'AO2408', 'AO2409', 'AO2410', 'AO2411', 'AO2501', 'AO2502', 'AO2505', 'AO2509', 'AO2601',
    'AO2605', 'AO2609', 'AO2610', 'AO2701'],
}

const ecHistory = {
  product: 'ec', through: '2026-12-02',
  contracts: ['EC2404', 'EC2406', 'EC2408', 'EC2410', 'EC2412', 'EC2502', 'EC2504', 'EC2506', 'EC2508',
    'EC2510', 'EC2512', 'EC2602', 'EC2604', 'EC2606', 'EC2607', 'EC2608', 'EC2610', 'EC2611',
    'EC2612', 'EC2701'],
}

// Admission to this list follows verification of a complete native Run.
const registry: readonly NewowFillRun[] = [
  { ...trend, frequency: '15m', runId: 'd7f02e7774e6420cb7b5e34cd91c7ae3',
    resultDigest: 'a4a2005d53b9c868a034687edcd86752fc4608323bacf34fc9eca468d5c51eb5' },
  { ...oscillation, frequency: '15m', runId: 'fe5223fa43d247698e59f0d14f66199e',
    resultDigest: 'd79c8a20d7e358adc0242217487f7393acf0b2c051fa8bb55ea31f4f576102ba' },
  { ...trend, frequency: '30m', runId: 'b81d97fa07a2414494487803aa3aeffe',
    resultDigest: '6c76bf3c92c0eb47cd432131dbb20c3dfced5d81ca62b313aa74bc3be0ad8b46' },
  { ...oscillation, frequency: '30m', runId: '9044f40544f4463195b1cfebe4832717',
    resultDigest: '8fc258b8062d48bf89f8999482c69d51591cc1d7e6e2fd1a063e1dd18ec22c49' },
  { ...trend, frequency: '60m', runId: 'f27f1de13f3b4ad29567ca9faecf7ff1',
    resultDigest: 'b7d26d5ae4c8dbb389828e7a91b3f0d762a766237eb8e3498fc9987cc0e9b75d' },
  { ...oscillation, frequency: '60m', runId: '8a91c65030d145fcb3c53dcbfcb02691',
    resultDigest: '5ea3b6a9ff0af58495c3befc638d209b1444d4c7055b55481518a0cfdbc7d066' },
  { ...ironOreTrend, frequency: '15m', runId: 'd763699785814a30a0d0fc89099b4af1',
    resultDigest: '5ad7e689fc78f94a0be383c2e501605a90153b2e7e78ba86a2b9634d514167b9' },
  { ...ironOreOscillation, frequency: '15m', runId: 'e848cc3a3011419189e33e5e69756564',
    resultDigest: 'b2c873e889203a6f7a9c2db1800069f2aa973bd1ee14f56cde17ae7ac93a13fd' },
  { ...ironOreTrend, frequency: '30m', runId: '574f3cf9508a4df6aa0df5934f149ef1',
    resultDigest: 'afad256d9a51baa03158562a82a2cbb77db0aad234f431659c87356c02b3357e' },
  { ...ironOreOscillation, frequency: '30m', runId: '0ba59cc84808456eaecea12000cc7bd3',
    resultDigest: '2cd0451aab16ded1c3988f64ffde35ceceec384c4b5b80a73225af1b9cece2b9' },
  { ...ironOreTrend, frequency: '60m', runId: 'cbdafe639f6349beac2d1ac23ae1e350',
    resultDigest: 'ac835ea3b3f0a1ff7fcc1d865d64afc1a74a40a0a608592b85b2f9b51922d61c' },
  { ...ironOreOscillation, frequency: '60m', runId: '0633cbe2761f49f1a461597021ef78e2',
    resultDigest: '85ead666d1ce988a92cbf1b87e52537f5bb67bf62314fefbbe492caab85a22ae' },
  { ...cokeTrend, frequency: '15m', runId: '5f90b79041bf400c83160c0082f75366',
    resultDigest: '53d9993502bd10b954ba9a2035db3babf2321789e7cdc6a861c549633bfef773' },
  { ...cokeOscillation, frequency: '15m', runId: '6fb6825711de4d25b83bb6101e3f604d',
    resultDigest: 'e930715ecd443c84ff36be5d86e696177d75db85b73b534bbf8c1be656d9e8f2' },
  { ...cokeTrend, frequency: '30m', runId: '5774f53e1ef449a6b20443a2c2961b34',
    resultDigest: 'f4451e5e752d25f6c2d0dd80e02cfcf5193e46569d8e2ffe4ee1660e619583c2' },
  { ...cokeOscillation, frequency: '30m', runId: '284e1e3818c9450798e2ac4074d68a47',
    resultDigest: 'd187bcfc65eb6e643885c2d4d5a18f9e0f943e3bf92f8a2140d32ab8e3a80369' },
  { ...cokeTrend, frequency: '60m', runId: 'e6743cd01f894dd883eae9a51fc44b4b',
    resultDigest: '19d3b03dbb890f3a845d4d02c54c8369e603022469aa51322469f5f7e3a58ebe' },
  { ...cokeOscillation, frequency: '60m', runId: '1dee9f316a774759b08a9f543b55216e',
    resultDigest: 'a4d1f5bbde2b1e168dba3bc81770b9f8dc8dbbb376cdba3a8c8983f020633831' },
  { ...pTrend, frequency: '15m', runId: '5f71779e937d4b01a92f1a62015d550b',
    resultDigest: 'e272c8ffce040eddf1e07bf4ad3b1857ebc9d4fae1a1535a220d6c3ff531ccd3' },
  { ...pOscillation, frequency: '15m', runId: '2ab27c0bdbe8461bbf78d2eeafef9dc6',
    resultDigest: '48852a3f80a4240f7183f7457f99240f3e01bad45e57d6ae5ddc173c2648a1a7' },
  { ...pTrend, frequency: '30m', runId: '07a89a4309d64dbaba98e7357dbf5dc7',
    resultDigest: '31fed94b222946b0e254ad7177161d1b2b9745f09b0f5882c741b65e8e21ec4d' },
  { ...pOscillation, frequency: '30m', runId: 'f029e4ff3a4149d8bd3f415205c4bfa7',
    resultDigest: '01341779b46ed941c0fb21fc5a9f54c9a36cc10572260244819536423d5d76c1' },
  { ...pTrend, frequency: '60m', runId: 'a9b2d51f5dff46a4963ea8d6a1dfcedb',
    resultDigest: '33061b06d97a6d7814f5ffba86d0e12a1363f3f28c271e96c7de7d91c8baf196' },
  { ...pOscillation, frequency: '60m', runId: '0b34f161154b41bc9979015c03eccca5',
    resultDigest: '2f3c13d16648cf1a8418a3f4353c18d90f426f02f0ba7fcead8ef9f3da9c95f9' },
  { ...siOscillation, frequency: '15m', runId: '544845f4c15d4805a19f140f54bd0093',
    resultDigest: '5368627a55480d4b3687d28d23e434a799ca11e83497b0e4d53bc66ed60ccb93' },
  { ...siOscillation, frequency: '30m', runId: '0653aadb278b4dcba7df97a28a9f3e93',
    resultDigest: '16049aed1d24a8dece8c1a4d3af21753607fc61cb94101e0ad80e994e3bfb991' },
  { ...siOscillation, frequency: '60m', runId: '061c340fc4af4237a6884b4e6cc9af75',
    resultDigest: 'c8741b26f310e06211dc8d6c14aa5490db33f51db8a0e8a16ae7598079ab9453' },
  { ...plHistory, strategy: 'trend', frequency: '15m', since: '2025-07-30',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'a99a7bac3eb74652ac6a8f92c1a195fd',
    resultDigest: '4b3aea2d2c8a123f6178bbd90e25d27de28018130fc6c58a179cf5d315dc9279' },
  { ...plHistory, strategy: 'oscillation', frequency: '15m', since: '2025-07-23',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '21541bdf82654067a332f3ea6555e1f2',
    resultDigest: '36dbaaaab4728843e725ec994a60fe92330f575f9a9d0249099da900051dcfa5' },
  { ...plHistory, strategy: 'trend', frequency: '30m', since: '2025-08-06',
    formulaVersion: 'newow_trend_band_page_v3', runId: '86d0102959e442d6b5a5bb7ae2f288bc',
    resultDigest: 'e8ec26d0fb9816aec750303d9b86d3344718b8e8d3598bc6541d590c4e7d7a18' },
  { ...plHistory, strategy: 'oscillation', frequency: '30m', since: '2025-07-24',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'd568b8a5198a46fcafae0b3f6eac4e08',
    resultDigest: 'f49484eab8b08244ca6619c9536d75c60973a2cd5cba3e26a94a243ee9af9f32' },
  { ...plHistory, strategy: 'trend', frequency: '60m', since: '2025-08-15',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'dee3adaea7254d1fa27725317df3aeaf',
    resultDigest: '7b75308beb4688f5d62a78f44b36a95b27b42c114d6fdf3d0aa288c480162e5e' },
  { ...plHistory, strategy: 'oscillation', frequency: '60m', since: '2025-07-25',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'b58ede88c9124532b6ecca272d5b4d0d',
    resultDigest: 'b791f9c164350aefe5da9c4a2ffbd5a05b403c0a8a68b37987ebeb827c2621ba' },
  { ...prHistory, strategy: 'trend', frequency: '15m', since: '2024-09-09',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'c3936dc548ee4904a9f7c7a05464a8dd',
    resultDigest: 'd2b29a77ee01167a6c88a71870cb7fa25842e5f79c84c0d2418d7a9f60fddff2' },
  { ...prHistory, strategy: 'oscillation', frequency: '15m', since: '2024-09-02',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'a250a60d8ccc48f8a276ea8bfe43a11a',
    resultDigest: 'c6af3241c187ab39bc127b7cd56078fe30d710936289f8ccdb7f1cb12c23fdc8' },
  { ...prHistory, strategy: 'trend', frequency: '30m', since: '2024-09-18',
    formulaVersion: 'newow_trend_band_page_v3', runId: '499ed2f6c03c4b44bf12575193cc9d19',
    resultDigest: '45af0d36d5ddfdd778db57eb2075cf8e35ff80cb80abf42c2fc073dbcc1cb68f' },
  { ...prHistory, strategy: 'oscillation', frequency: '30m', since: '2024-09-03',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '829354fb02db4a84b3deb9a32d88e38a',
    resultDigest: '1ece0698e80fa5bee6029aa2b2ad6d62006c03cf34d25944eaefe35fef70a75b' },
  { ...prHistory, strategy: 'trend', frequency: '60m', since: '2024-09-27',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'aab47ed572f940218dda0bd64bd955b2',
    resultDigest: 'bf04c3a454e9809b66a9c5b8fe0583d8ec02212550a2445051f17ecafe1a837b' },
  { ...prHistory, strategy: 'oscillation', frequency: '60m', since: '2024-09-04',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'a29ca90f91b44dbba8e9f9160374ef26',
    resultDigest: '1f9a6b15e8858c4d8e2203e39bf8b21a761ea865da6351fff8d2eda713e57d2e' },
  { ...pxHistory, strategy: 'trend', frequency: '15m', since: '2023-09-25',
    formulaVersion: 'newow_trend_band_page_v3', runId: '9fdff0ff90d3418eb0780a89bf79be12',
    resultDigest: '4710d82b9379e4a272242f3feccb6a8376d5547d8b4530bf5d81d7a8a8270091' },
  { ...pxHistory, strategy: 'oscillation', frequency: '15m', since: '2023-09-18',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '1e7164e2b26f425bb834a440f7faa0b7',
    resultDigest: 'a406518df9cd45e0c96f4b549fc383d3dadde8a970eb5cc288789b40cac50790' },
  { ...pxHistory, strategy: 'trend', frequency: '30m', since: '2023-10-10',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'dd29b524da94405b99aa67a2204d9963',
    resultDigest: 'fff4a9d79b227ad3e599aa0dce3a352c7d5677353e8bf0738e575a8bb3855049' },
  { ...pxHistory, strategy: 'oscillation', frequency: '30m', since: '2023-09-19',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'a76b1be7bc9042ed900a60ee57a3b746',
    resultDigest: 'b4bef4e0b71a40ebb5da6c749bc19a61f0b35c2eead9ee1b962514c0b9023209' },
  { ...pxHistory, strategy: 'trend', frequency: '60m', since: '2023-10-19',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'ada626201bf34168a1651108af5ade31',
    resultDigest: '669ddbb8ff3d48f15bae0d73f59ffdbf40641956bb5ae2cbcbe521e532aece5f' },
  { ...pxHistory, strategy: 'oscillation', frequency: '60m', since: '2023-09-20',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'c434dbcc4c004fc9aafd35f45c29ca19',
    resultDigest: 'baa60f32e6b99bedca7f228c8f025e7a8730dacfda813da0ede2cf8ba2ec9968' },
  { ...shHistory, strategy: 'trend', frequency: '15m', since: '2023-09-25',
    formulaVersion: 'newow_trend_band_page_v3', runId: '46a1b0974a604cf29708e82fc04fe321',
    resultDigest: '12c14eb489b59137c21640f67ddd6a2b16172f7fab4b3e60e97b3050cc1409f1' },
  { ...shHistory, strategy: 'oscillation', frequency: '15m', since: '2023-09-18',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'be0d237aa22f41c6a6dac7062c843cd0',
    resultDigest: 'af2d3617859b4045a1a246b5c804a20be6e0222af2f92b23099a0e1d1f0ce3de' },
  { ...shHistory, strategy: 'trend', frequency: '30m', since: '2023-10-10',
    formulaVersion: 'newow_trend_band_page_v3', runId: '402c04066d5c45fb889e17b4ad9495f1',
    resultDigest: '79b64676579b41fe45fb2bf52abb4f4831a5fd862f294569b6177f46f45fb9ad' },
  { ...shHistory, strategy: 'oscillation', frequency: '30m', since: '2023-09-19',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'b773b231b5ba40dea593a94403545441',
    resultDigest: '45408f90c18458ca352234197e704c26d294ac223d3a8be78fdfbc01d7f6e48a' },
  { ...shHistory, strategy: 'trend', frequency: '60m', since: '2023-10-19',
    formulaVersion: 'newow_trend_band_page_v3', runId: '1b2b3cd84035414bb01f9f482910c529',
    resultDigest: 'a6d87dcbde1b717474f591014375843f686ed9dd0f58535d55fc34b62917a4e8' },
  { ...shHistory, strategy: 'oscillation', frequency: '60m', since: '2023-09-20',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '7f898927fa9245ab9663810fd0f828d8',
    resultDigest: '67cf718eb011fa1e434490230518465ef7301ac212d1f2be13b45633a6a9e67c' },
  { ...lcHistory, strategy: 'trend', frequency: '15m', since: '2023-08-02',
    formulaVersion: 'newow_trend_band_page_v3', runId: '223261fea9bd40318c58daff2764b65f',
    resultDigest: '833d38bcce93f60903117f0e48071117a8286466fc0ee44ed3a519fa50013b63' },
  { ...lcHistory, strategy: 'oscillation', frequency: '15m', since: '2023-07-24',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '20bb83235f334334a9254a549cda2136',
    resultDigest: '3fa26fb8e3fd37fd696a48dc8baf9ccf49e508821e292d57a8142f60879f9f3c' },
  { ...lcHistory, strategy: 'trend', frequency: '30m', since: '2023-08-11',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'c53fabfd4d684d58bb114658afee4ca5',
    resultDigest: 'adf866b0c69cb8d99011bb9c9a9cced9f92b880e9df31a7c08fa0fdd3b4e0395' },
  { ...lcHistory, strategy: 'oscillation', frequency: '30m', since: '2023-07-25',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'e7b933f0492f488497b991e5f3139319',
    resultDigest: '2c92d4dc9e407d7ef5477e425be5e04e2053ccd54d18b6945c86b55020e8900f' },
  { ...lcHistory, strategy: 'trend', frequency: '60m', since: '2023-08-24',
    formulaVersion: 'newow_trend_band_page_v3', runId: '7c6f7dd4ebc047d79c0718c1c51d9783',
    resultDigest: '6d438b86ee628fe4e8e1fe22e9c2535049408ddcc654926a01555c4d026a92de' },
  { ...lcHistory, strategy: 'oscillation', frequency: '60m', since: '2023-07-26',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '6e974fa4abe7451aa3dd0c674cdbb57c',
    resultDigest: '84059cca5c0c4bab5f7955bd44f739b654a5de4ce7500ae1b3e34a13db1bf3d3' },
  { ...psHistory, strategy: 'trend', frequency: '15m', since: '2025-01-08',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'a0aa1a88a60142409ae9faabc8cdadd6',
    resultDigest: '8c7d13be3e7b4ef1b715f71a584dacb2d6a031aa0a49fb94ad4f4a4b652cda87' },
  { ...psHistory, strategy: 'oscillation', frequency: '15m', since: '2024-12-27',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'e8b3597ef10e40ee9b1227a1326f048c',
    resultDigest: 'ccf6edce50535988a482e992d05f2d72188dbcfd02bb392904a0d859806fa19c' },
  { ...psHistory, strategy: 'trend', frequency: '30m', since: '2025-01-17',
    formulaVersion: 'newow_trend_band_page_v3', runId: '3f620c2649cb48d48b3a51c24e0ef885',
    resultDigest: 'd873324268bbd4b205d2029c96ab2b245eacb0d5c34d0e8847bd74454ae68695' },
  { ...psHistory, strategy: 'oscillation', frequency: '30m', since: '2024-12-30',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '47b2c8aa1b1d4adc8daaf70ada6243be',
    resultDigest: 'cb20a750810b417dd0b85367cb0569b0b60f05e3578a8360b8c6436ad6587ab6' },
  { ...psHistory, strategy: 'trend', frequency: '60m', since: '2025-02-07',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'b5290f14f5ef412f8bbefbe8a30060e9',
    resultDigest: 'd0e22a9dc3bcb83e8bd0f345ff25f3592f0e524376f7dcb0f8d0612ec75baf87' },
  { ...psHistory, strategy: 'oscillation', frequency: '60m', since: '2024-12-31',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'a09e875fb8234f0d98e64e8e6ddf3c1d',
    resultDigest: '8ed1fa76c5a55d38ad3fee1e42c918cf8c5d11cc9bc6321b51e2344ca1aaf6a3' },
  { ...aoHistory, strategy: 'trend', frequency: '15m', since: '2023-06-28',
    formulaVersion: 'newow_trend_band_page_v3', runId: '3fbf94d77f5840afa675be38c50f7e1a',
    resultDigest: 'aaf98cd7be27fc8dea14b31831cc9ca5082afd2676a8f9abaf7aa0ddacaa3f41' },
  { ...aoHistory, strategy: 'oscillation', frequency: '15m', since: '2023-06-20',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '55a9916041c447d0aebb390bdfb93426',
    resultDigest: '0e66309c6127faab2351d15d9cb53771154d8d8bca7afa87250e7027cc590ee0' },
  { ...aoHistory, strategy: 'trend', frequency: '30m', since: '2023-07-04',
    formulaVersion: 'newow_trend_band_page_v3', runId: '7217d82547994d2fb5a01bda1495d3d4',
    resultDigest: '0a82a51dc13f952daab2d3137005c4f5a6a69e3597bb024df19c07450e9e1268' },
  { ...aoHistory, strategy: 'oscillation', frequency: '30m', since: '2023-06-21',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'c633be73a9d9495bb58155f19973e7fc',
    resultDigest: '41d67d43b1a44781ff378e67c03a66ca65d40ffc2811e20fd995a4e7387a2a8f' },
  { ...aoHistory, strategy: 'trend', frequency: '60m', since: '2023-07-12',
    formulaVersion: 'newow_trend_band_page_v3', runId: '34ffdb9a260246c8b181f60d47045e18',
    resultDigest: '1d6cda66b7b95bab64d45a14d629e42d52092c383c9556bc247b66626631d459' },
  { ...aoHistory, strategy: 'oscillation', frequency: '60m', since: '2023-06-21',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '89b3db37250447bba802adef0073a728',
    resultDigest: 'eb528181401ce7b05406d33b69a11e4659eb4b275248c2dc2d46515fbada6d8f' },
  { ...ecHistory, strategy: 'trend', frequency: '15m', since: '2023-08-30',
    formulaVersion: 'newow_trend_band_page_v3', runId: '8dda403bc40c4c238d35d9e1c242d43e',
    resultDigest: 'a5addd51b31dcca6e0f3c0ac65bf0a99b034918c3d6af75df65143b5e0c667f2' },
  { ...ecHistory, strategy: 'oscillation', frequency: '15m', since: '2023-08-21',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '6213f2f197d24345bb0348c8831e3d70',
    resultDigest: '1ebebc3020c37dca05d5d9118120132e65e2635ab80016010e7e82f87002fc60' },
  { ...ecHistory, strategy: 'trend', frequency: '30m', since: '2023-09-08',
    formulaVersion: 'newow_trend_band_page_v3', runId: 'da63f99ed46f4a67a6c63cb0dae4d51a',
    resultDigest: '709197f990424d3519858addde1d4a3086bc3c5e081cb110a3f16944032c9af6' },
  { ...ecHistory, strategy: 'oscillation', frequency: '30m', since: '2023-08-22',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: 'f403f3b477774789a3e5a5056d81a99a',
    resultDigest: '783ee1e3f7c65750b54a36b181814daa532814cfd9ea95f7483652d23af7b30d' },
  { ...ecHistory, strategy: 'trend', frequency: '60m', since: '2023-09-21',
    formulaVersion: 'newow_trend_band_page_v3', runId: '663bae7b38d4495b8ceef0361ca64202',
    resultDigest: 'c370fe12d23787e726ae2145e7ee19cb40a6396c69ff6be0642983e6eed4e122' },
  { ...ecHistory, strategy: 'oscillation', frequency: '60m', since: '2023-08-23',
    formulaVersion: 'newow_oscillation_trueup_kernel111_v1', runId: '5110d73258ca460ba5d09996d98e19a5',
    resultDigest: '1bf37b1347ea0743cb078dfeab0a7bcedcb353ce1b369e422373c7efdeba0a6f' },
]

export const newowFillStrategyLabel = { trend: '趋势', oscillation: '震荡' } as const

export function matchingNewowFillRuns(product: string, frequency: string) {
  return registry.filter(run => run.product === product && run.frequency === frequency)
}

export interface NewowFillWindow { contract: string; after: string; through: string }

const windowMs = 14 * 86_400_000
const minuteMs = 60_000

function admittedBar(run: NewowFillRun, bar: BarData) {
  return bar.marketSource === 'canonical' && bar.confirmed !== false && !!bar.trading_day
    && bar.trading_day >= run.since && bar.trading_day <= run.through
    && !!bar.physicalContract && run.contracts.includes(bar.physicalContract)
}

export function newowFillWindows(run: NewowFillRun, bars: readonly BarData[], viewport: KlineBarWindow) {
  const from = Date.parse(viewport.from), through = Date.parse(viewport.through)
  if (!Number.isFinite(from) || !Number.isFinite(through) || through < from) return []
  const lookback = Number.parseInt(run.frequency, 10) * minuteMs + minuteMs
  const windows = new Map<string, NewowFillWindow>()
  for (const bar of bars) {
    const end = Date.parse(bar.time)
    if (!(end >= from && end <= through && admittedBar(run, bar))) continue
    const contract = bar.physicalContract!
    for (let start = Math.floor((end - lookback) / windowMs) * windowMs; start < end; start += windowMs) {
      windows.set(contract + ':' + start, {
        contract, after: new Date(start).toISOString(), through: new Date(start + windowMs).toISOString(),
      })
    }
  }
  return [...windows.values()]
}

export interface NewowChartFill {
  native_trade_id: string
  contract: string
  trading_day: string
  chart_bar_end: string
  native_fill_at: string
  modeled_fill_at: string
  position_effect: string
  side: string
  price: string
  quantity: number
}

const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

export function newowFillMarkers(run: NewowFillRun, bars: readonly BarData[], fills: readonly NewowChartFill[]): KlineMarker[] {
  const anchors = new Map(bars.filter(bar => admittedBar(run, bar)).map(bar => [Date.parse(bar.time), bar]))
  const markers = new Map<string, KlineMarker>()
  for (const fill of fills) {
    const end = Date.parse(fill.chart_bar_end)
    const at = Date.parse(fill.native_fill_at)
    const bar = anchors.get(end)
    if (!Number.isFinite(at) || at > end || !bar || fill.contract !== bar.physicalContract
      || fill.trading_day !== bar.trading_day) continue
    const opening = fill.side === 'BUY' && fill.position_effect === 'OPEN'
    const closing = fill.side === 'SELL' && (fill.position_effect === 'CLOSE' || fill.position_effect === 'CLOSE_TODAY')
    if ((!opening && !closing) || !fill.native_trade_id || !Number.isFinite(Number(fill.price))
      || Number(fill.price) <= 0 || !Number.isSafeInteger(fill.quantity) || fill.quantity <= 0) continue
    const id = run.runId + ':' + fill.contract + ':' + fill.native_trade_id
    const label = opening ? '回测开仓' : '回测平仓'
    markers.set(id, {
      id, time: bar.time, label,
      tooltip: [newowFillStrategyLabel[run.strategy] + ' · ' + label, beijingTime.format(at),
        fill.contract, fill.price, fill.quantity + ' 手'].join(' · '),
      tone: opening ? 'up' : 'down', position: opening ? 'belowBar' : 'aboveBar', shape: opening ? 'arrowUp' : 'arrowDown',
      fact: {
        layer: 'backtest_fills', frequency: run.frequency, physicalContract: fill.contract,
        sourceIdentity: run.resultDigest, formulaVersion: run.formulaVersion,
      },
    })
  }
  return [...markers.values()]
}

import { escapeHtml, shortenText } from '../../lib/dom.js';
import {
  baseCode,
  baseName,
  getAllSupportedPairs,
  getLanguagePair,
  pairLabel,
  targetCode,
  targetName,
  targetTextAttrs,
} from '../../lib/language.js';
import { statusInfo, store } from '../../lib/state.js';
import { SHELF_FILTERS, SORT_OPTIONS, sortArticles, sortLabelFor, targetRatioOf } from './query.js';

const FALLBACK_STARTER_PAIR_IDS = [
  'en-es',
  'en-fr',
  'en-ja',
  'en-ko',
  'en-de',
  'en-zh',
  'en-it',
  'en-pt',
  'en-ru',
  'en-ar',
  'ja-ko',
];

function collectStarterPairIds({ starterPairs, articles, status } = {}) {
  const ids = new Set();
  const addId = (id) => {
    const norm = String(id || '').trim().toLowerCase();
    if (norm) ids.add(norm);
  };
  let hasExplicitSource = false;
  if (Array.isArray(starterPairs)) {
    starterPairs.forEach(addId);
    hasExplicitSource = true;
  } else {
    const statusObj = status !== undefined ? status : statusInfo;
    if (Array.isArray(statusObj?.starter_pairs)) {
      statusObj.starter_pairs.forEach(addId);
      hasExplicitSource = true;
    }
  }
  if (Array.isArray(articles) && articles.length) {
    for (const art of articles) {
      if (art && !art.imported && art.language_pair) addId(art.language_pair);
    }
    hasExplicitSource = true;
  }
  if (!hasExplicitSource) {
    FALLBACK_STARTER_PAIR_IDS.forEach(addId);
  }
  return ids;
}

const STARTER_PRESETS_BY_BASE = {
  en: [
    {
      id: 'en-a1-bakery',
      level: 'A1',
      title: 'Warm bread at the corner bakery',
      summary: 'A short everyday morning bakery scene.',
      text: 'Every morning I walk to the small bakery on the corner before the street gets busy. Warm bread sits near the window and the baker greets each neighbor by name.\n\nI buy a loaf and a cup of coffee, then sit on a park bench for ten quiet minutes before starting my day.',
    },
    {
      id: 'en-a2-train',
      level: 'A2',
      title: 'The evening train in the rain',
      summary: 'An evening commute home through a rainy city.',
      text: 'When the evening rain began, commuters gathered under the station roof with dark umbrellas. I boarded the quiet local train and found a window seat.\n\nShop lights reflected along the wet streets outside, turning an ordinary ride home into a calm pause at the end of the afternoon.',
    },
    {
      id: 'en-b1-reading',
      level: 'B1',
      title: 'Why slow reading sticks',
      summary: 'A short essay on the value of unhurried reading.',
      text: 'Even when short summaries are everywhere, a few uninterrupted paragraphs still teach more than a dozen quick headlines. Following one idea across a scene gives new words real context.\n\nWhen you return to those phrases a day later, the memory of the story helps the vocabulary surface naturally.',
    },
  ],
  es: [
    {
      id: 'es-a1-cafe',
      level: 'A1',
      title: 'Un café tranquilo por la mañana',
      summary: 'A short everyday morning café scene.',
      text: 'Cada mañana camino hasta el pequeño café de la esquina antes de empezar el día. La panadera abre la puerta a las siete y el olor del pan recién horneado llena toda la calle.\n\nMe siento cerca de la ventana con una taza de café con leche y un cuaderno. Observo a los vecinos que saludan con calma mientras compran fruta fresca en el mercado. Es un momento sencillo, pero me ayuda a pensar con claridad.',
    },
    {
      id: 'es-a2-tren',
      level: 'A2',
      title: 'El último tren bajo la lluvia',
      summary: 'An evening commute home through a rainy city.',
      text: 'Cuando empezó a llover sobre la estación, el andén se llenó de paraguas oscuros y pasos apresurados. Subí al último tren de la tarde y encontré un asiento libre junto a la ventanilla empañada.\n\nMientras el tren salía del centro, las luces de las tiendas se reflejaban en el agua como líneas doradas. Una mujer frente a mí leía una novela antigua con mucha atención, y el sonido constante de las vías convirtió el viaje en un descanso inesperado.',
    },
    {
      id: 'es-b1-mercado',
      level: 'B1',
      title: 'Por qué los mercados de barrio siguen vivos',
      summary: 'A short essay on neighborhood markets and daily habits.',
      text: 'Aunque hoy resulta muy fácil pedir casi cualquier producto desde el teléfono, los mercados de barrio mantienen una vitalidad difícil de sustituir. No se trata solo de comprar ingredientes de temporada, sino de conservar una red cotidiana de conversaciones breves y recomendaciones honestas.\n\nQuienes trabajan detrás del mostrador recuerdan qué variedad de manzana prefiere cada familia y avisan cuando llega una cosecha especialmente buena. Esa confianza acumulada transforma una compra rutinaria en parte de la vida comunitaria.',
    },
  ],
  fr: [
    {
      id: 'fr-a1-boulangerie',
      level: 'A1',
      title: 'Le pain chaud du matin',
      summary: 'A simple morning visit to the corner bakery.',
      text: 'Tous les matins, je descends la rue calme jusqu’à la boulangerie du quartier. La vitrine s’illumine tôt et une douce odeur de pain chaud flotte déjà sur le trottoir.\n\nJe prends une baguette croustillante et deux croissants encore tièdes. La boulangère sourit, parle du temps qu’il fait et souhaite une bonne journée à chaque client. En rentrant chez moi, la ville commence tout juste à s’éveiller.',
    },
    {
      id: 'fr-a2-librairie',
      level: 'A2',
      title: 'La petite librairie près du canal',
      summary: 'Browsing a quiet neighborhood bookshop in the rain.',
      text: 'Quand une averse d’automne surprend les promeneurs près du canal, beaucoup poussent la porte en bois de la petite librairie. À l’intérieur, des lampes jaunes éclairent des tables couvertes de romans, de carnets et d’essais.\n\nLe libraire laisse chacun feuilleter tranquillement sans jamais se presser. On entre souvent pour s’abriter dix minutes, et l’on ressort finalement avec un livre choisi sur un coup de cœur.',
    },
    {
      id: 'fr-b1-marche',
      level: 'B1',
      title: 'Pourquoi la marche éclaire les idées',
      summary: 'An essay on how walking helps clear the mind.',
      text: 'Depuis des siècles, écrivains et chercheurs remarquent qu’une promenade sans objectif précis débloque souvent un problème qui résistait devant un bureau. Le rythme régulier des pas libère l’attention de l’écran et laisse l’esprit relier des souvenirs dispersés.\n\nMême vingt minutes dans un parc suffisent à ralentir le fil des pensées. Loin des notifications constantes, les détails du paysage offrent une pause qui rend le retour au travail plus net et plus serein.',
    },
  ],
  ja: [
    {
      id: 'ja-a1-bakery',
      level: 'A1',
      title: '朝のパン屋さん',
      summary: 'A gentle morning visit to a local bakery.',
      text: '毎朝七時ごろ、家の近くの小さなパン屋さんが開きます。ドアを開けると、焼きたてのパンのあたたかい香りが広がります。\n\nわたしはいつも食パンとあんぱんを一つずつ買います。店の人は笑顔で「おはようございます」と言ってくれて、一日の始まりが少し楽しくなります。',
    },
    {
      id: 'ja-a2-station',
      level: 'A2',
      title: '雨の夕方の駅で',
      summary: 'Waiting for a train on a rainy evening.',
      text: '夕方になって急に雨が降り出し、駅のホームには傘を持った人がたくさん集まりました。電光掲示板を見ると、次の電車は三分遅れているようです。\n\n濡れた線路に駅の明かりが映って、いつもより静かな景色に見えました。温かいお茶を飲みながら待っていると、遠くから電車の光がゆっくり近づいてきました。',
    },
    {
      id: 'ja-b1-bookshop',
      level: 'B1',
      title: '小さな本屋が街に残すもの',
      summary: 'A short essay on neighborhood bookshops.',
      text: 'インターネットで何でもすぐに注文できる時代になっても、街角の小さな本屋には独特の役割があります。目的の一冊を探すだけでなく、棚を眺めるうちに思いがけないテーマと出会えるからです。\n\n店主が季節に合わせて並べた本や手書きの短い紹介文は、その街の関心を静かに映し出します。ページをめくる数分間が、日常の視野を少し広げてくれます。',
    },
  ],
  ko: [
    {
      id: 'ko-a1-cafe',
      level: 'A1',
      title: '동네 작은 카페의 아침',
      summary: 'A calm morning routine at a neighborhood café.',
      text: '매일 아침 여덟 시가 되면 집 앞 작은 카페의 문이 열립니다. 안으로 들어가면 고소한 커피 향과 따뜻한 빵 냄새가 가득합니다.\n\n나는 창가 자리에 앉아 따뜻한 차를 마시며 오늘 할 일을 천천히 적습니다. 창밖으로 출근하는 사람들이 지나가고, 조용한 음악이 아침 시간을 편안하게 만들어 줍니다.',
    },
    {
      id: 'ko-a2-river',
      level: 'A2',
      title: '저녁 강변 산책길',
      summary: 'An evening walk along the river after work.',
      text: '해가 지기 시작할 무렵 강변 산책로에는 바람이 선선하게 불어옵니다. 자전거를 타는 사람들과 천천히 걷는 가족들이 길 위에서 자연스럽게 어우러집니다.\n\n다리 위의 불빛이 물결에 길게 비치는 모습을 바라보고 있으면 하루 동안 쌓였던 피로가 조금씩 사라집니다. 짧은 산책이지만 내일을 준비하는 좋은 쉼표가 됩니다.',
    },
    {
      id: 'ko-b1-market',
      level: 'B1',
      title: '동네 서점이 오래 사랑받는 이유',
      summary: 'A short essay on why independent bookshops endure.',
      text: '온라인으로 원하는 책을 몇 초 만에 주문할 수 있는 시대에도 동네 서점을 찾는 발길은 쉽게 끊기지 않습니다. 서점 안에서는 검색창에 입력하지 않았던 낯선 제목과 우연히 마주칠 수 있기 때문입니다.\n\n서점 주인이 직접 고른 책과 짧은 메모는 독자에게 대화를 건네는 역할을 합니다. 잠시 머물며 책장을 넘기는 경험은 바쁜 일상 속에서 생각을 정리할 여유를 선물합니다.',
    },
  ],
  de: [
    {
      id: 'de-a1-bakery',
      level: 'A1',
      title: 'Frisches Brot am Morgen',
      summary: 'A simple morning visit to the corner bakery.',
      text: 'Jeden Morgen gehe ich kurz nach sieben Uhr zur kleinen Bäckerei an der Ecke. Schon vor der Tür riecht es nach warmem Brot und frischem Kaffee.\n\nIch kaufe zwei Brötchen und ein Stück Apfelkuchen für später. Die Bäckerin grüßt freundlich und wünscht allen Kunden einen guten Start in den Tag.',
    },
    {
      id: 'de-a2-tram',
      level: 'A2',
      title: 'Die Abendbahn im Regen',
      summary: 'Riding the tram home through a rainy evening.',
      text: 'Als am späten Nachmittag der Regen einsetzte, füllte sich die Haltestelle schnell mit bunten Schirmen. Ich stieg in die Straßenbahn ein und fand einen Platz direkt am Fenster.\n\nDraußen spiegelten sich die Lichter der Geschäfte auf dem nassen Pflaster. Während die Bahn ruhig durch die Nebenstraßen fuhr, konnte ich endlich tief durchatmen und den Tag hinter mir lassen.',
    },
    {
      id: 'de-b1-solar',
      level: 'B1',
      title: 'Warum kleine Nachbarschaftsprojekte wirken',
      summary: 'A short essay on local community energy initiatives.',
      text: 'Große Veränderungen wirken oft abstrakt, solange sie nur in Berichten vorkommen. Wenn jedoch mehrere Haushalte einer Straße gemeinsam ein Dach für Solarenergie nutzen oder einen Hof begrünen, wird der Nutzen unmittelbar sichtbar.\n\nSolche Projekte sparen nicht nur Strom und Kosten, sondern bringen auch Menschen ins Gespräch, die sonst kaum Zeit füreinander finden. Genau diese greifbare Erfahrung motiviert viele Viertel zum Nachahmen.',
    },
  ],
  zh: [
    {
      id: 'zh-a1-tea',
      level: 'A1',
      title: '清晨的小茶馆',
      summary: 'A peaceful morning at a neighborhood tea shop.',
      text: '每天早上七点，街角的小茶馆就会准时开门。走进店里，淡淡的茶香和刚出笼的点心味道让人觉得很安心。\n\n我喜欢坐在靠窗的位置，慢慢喝一杯热茶，看窗外骑车上班的邻居。虽然只有二十分钟，但这一天的节奏都会变得从容起来。',
    },
    {
      id: 'zh-a2-canal',
      level: 'A2',
      title: '傍晚河边的灯火',
      summary: 'Walking along the canal as evening lanterns light up.',
      text: '傍晚六点以后，河边的微风凉快了许多。两岸的小店陆续点亮了暖黄色的灯笼，灯光轻轻倒映在水面上。\n\n我沿着石板路慢慢散步，听见远处传来轻快的聊天声和茶杯碰撞的声音。走完这一段路，白天的忙碌仿佛也被河水带走了。',
    },
    {
      id: 'zh-b1-rail',
      level: 'B1',
      title: '慢下来阅读的价值',
      summary: 'A short essay on the value of unhurried reading.',
      text: '信息更新得越快，人们越容易只看标题就匆匆划过。然而真正让人记住并产生思考的，往往是愿意花十来分钟静下心来读完的一段完整文字。\n\n当我们不再急着寻找结论，而是跟着作者的线索慢慢体会细节时，记忆和理解都会变得更加牢固。每天留出一点安静的阅读时间，本身就是一种很好的休息。',
    },
  ],
  it: [
    {
      id: 'it-a1-forno',
      level: 'A1',
      title: 'Pane caldo al forno sotto casa',
      summary: 'A short everyday morning bakery scene in Italian.',
      text: 'Ogni mattina cammino lungo la strada tranquilla fino al piccolo forno all’angolo prima che arrivi il traffico. La porta si apre alle sette e il profumo del pane appena sfornato riempie tutta la piazza.\n\nCompro una pagnotta croccante e un caffè caldo, poi saluto i vicini che passano con calma. Sono dieci minuti semplici, ma rendono la giornata più serena.',
    },
    {
      id: 'it-a2-stazione',
      level: 'A2',
      title: 'Il treno della sera sotto la pioggia',
      summary: 'Waiting for the evening train on a rainy platform.',
      text: 'Quando la pioggia autunnale ha iniziato a cadere sulla stazione, il binario si è riempito di ombrelli scuri e passi veloci. Sono salito sul treno regionale e ho trovato un posto libero accanto al finestrino.\n\nMentre il convoglio lasciava il centro, le luci dei negozi si riflettevano sull’asfalto bagnato. Il ritmo regolare delle rotaie ha trasformato il rientro in una pausa inattesa.',
    },
    {
      id: 'it-b1-mercato',
      level: 'B1',
      title: 'Perché i mercati di quartiere restano vivi',
      summary: 'A short essay on neighborhood markets and community.',
      text: 'Anche se oggi basta un telefono per ordinare quasi qualunque prodotto in pochi minuti, i mercati di quartiere conservano una vitalità difficile da sostituire. Non si va soltanto a scegliere frutta di stagione, ma a mantenere una rete quotidiana di saluti e consigli sinceri.\n\nChi lavora dietro il banco ricorda quali varietà preferisce ogni famiglia e avvisa quando arriva un raccolto speciale. Questa fiducia costruita nel tempo trasforma una spesa ordinaria in vita di comunità.',
    },
  ],
  pt: [
    {
      id: 'pt-a1-padaria',
      level: 'A1',
      title: 'Pão quente na padaria da esquina',
      summary: 'A simple morning visit to the corner bakery in Portuguese.',
      text: 'Todas as manhãs caminho pela rua tranquila até à pequena padaria da esquina antes de o bairro acordar. A porta abre às sete e o cheiro a pão quente espalha-se logo pelo passeio.\n\nPeço um café e dois pães frescos, cumprimento o padeiro e sento-me alguns minutos perto da janela. É um hábito simples que traz calma ao início do dia.',
    },
    {
      id: 'pt-a2-eletrico',
      level: 'A2',
      title: 'O elétrico da tarde sob a chuva',
      summary: 'Riding the tram home through a rainy neighborhood.',
      text: 'Quando a chuva começou a cair ao fim da tarde, a paragem encheu-se depressa de guarda-chuvas escuros. Entrei no elétrico antigo e encontrei um lugar livre junto à janela embaciada.\n\nLá fora, as luzes das lojas brilhavam nas pedras molhadas da calçada. Enquanto o elétrico subia devagar a colina, o som constante dos carris ajudou-me a deixar o cansaço para trás.',
    },
    {
      id: 'pt-b1-mercado',
      level: 'B1',
      title: 'Porque os mercados locais continuam essenciais',
      summary: 'A short essay on why local neighborhood markets endure.',
      text: 'Mesmo numa época em que é possível encomendar quase tudo através do telemóvel, os mercados de bairro mantêm um valor que vai além da conveniência. Quem visita as bancas procura produtos frescos da estação, mas encontra também conversas breves e recomendações de confiança.\n\nOs vendedores conhecem os gostos habituais dos vizinhos e partilham receitas simples para cada ingrediente. Esse contacto diário transforma uma compra rotineira num ponto de encontro vivo da cidade.',
    },
  ],
  ru: [
    {
      id: 'ru-a1-pekarnya',
      level: 'A1',
      title: 'Тёплый хлеб в маленькой пекарне',
      summary: 'A gentle morning visit to a corner bakery in Russian.',
      text: 'Каждое утро в семь часов я иду по тихой улице в маленькую пекарню на углу. Когда открывается дверь, вокруг сразу чувствуется аромат свежего хлеба и горячего кофе.\n\nЯ покупаю тёплую булку и чашку чая, здороваюсь с пекарем и смотрю в окно на просыпающийся город. Эти спокойные десять минут задают хороший ритм на весь день.',
    },
    {
      id: 'ru-a2-stantsiya',
      level: 'A2',
      title: 'Вечерний поезд под дождём',
      summary: 'An evening train ride home through a rainy city.',
      text: 'Когда к вечеру над станцией начался дождь, платформа быстро наполнилась тёмными зонтами и торопливыми шагами. Я вошёл в пригородный поезд и занял свободное место у окна.\n\nОгни магазинов и фонарей отражались на мокрых улицах, пока поезд медленно выезжал из центра. Ровный стук колёс превратил обычную дорогу домой в тихий отдых после рабочего дня.',
    },
    {
      id: 'ru-b1-biblioteka',
      level: 'B1',
      title: 'Зачем городу тихие районные библиотеки',
      summary: 'A short essay on the lasting value of neighborhood libraries.',
      text: 'Хотя сегодня почти любую книгу можно скачать за несколько секунд, небольшие районные библиотеки сохраняют особое место в городской жизни. Сюда приходят не только за редкими изданиями, но и за тишиной, в которой легче сосредоточиться на длинном тексте.\n\nКогда рядом сидят студенты, пенсионеры и читатели с блокнотами, пространство само по себе настраивает на вдумчивую работу. Такая общая тишина помогает замедлиться и вернуть вкус к внимательному чтению.',
    },
  ],
  ar: [
    {
      id: 'ar-a1-makhbaz',
      level: 'A1',
      title: 'خبز دافئ في مخبز الحي',
      summary: 'A calm morning visit to the neighborhood bakery in Arabic.',
      text: 'في كل صباح أمشي في الشارع الهادئ إلى المخبز الصغير عند الزاوية قبل أن تزدحم المدينة. يفتح الخباز الباب مبكرا وتنتشر رائحة الخبز الطازج في الهواء البارد.\n\nأشتري رغيفا دافئا وكوبا من الشاي، ثم أجلس دقائق قليلة قرب النافذة وأحيي الجيران. إنها بداية بسيطة تجعل اليوم أكثر هدوءا وصفاء.',
    },
    {
      id: 'ar-a2-mahatta',
      level: 'A2',
      title: 'قطار المساء تحت المطر',
      summary: 'Waiting for the evening train on a rainy platform in Arabic.',
      text: 'عندما بدأ المطر يتساقط فوق المحطة في المساء، امتلأ الرصيف بالمظلات الداكنة والخطوات السريعة. صعدت إلى القطار الهادئ ووجدت مقعدا فارغا بجانب النافذة.\n\nكانت أضواء المتاجر تنعكس على الشوارع المبللة بينما يبتعد القطار ببطء عن وسط المدينة. حول صوت السكة المنتظم رحلة العودة اليومية إلى استراحة مريحة.',
    },
    {
      id: 'ar-b1-suq',
      level: 'B1',
      title: 'لماذا تبقى أسواق الأحياء نابضة بالحياة',
      summary: 'A short essay on why neighborhood markets remain vital.',
      text: 'رغم سهولة طلب معظم الاحتياجات اليومية عبر الهاتف خلال دقائق، تحافظ أسواق الأحياء على حضور يصعب تعويضه. لا يزور الناس هذه الأسواق لاختيار الفاكهة الموسمية فحسب، بل للحفاظ على شبكة يومية من التحيات السريعة والنصائح الصادقة.\n\nيتذكر البائعون ما تفضله كل أسرة ويخبرون الجيران حين يصل محصول جديد مميز. هذه الثقة المتراكمة تحول التسوق المعتاد إلى جزء حي من حياة المجتمع.',
    },
  ],
};

export function isZeroStarterPair(pair = getLanguagePair(), opts = {}) {
  const id = String(typeof pair === 'string' ? pair : (pair?.id || '')).trim().toLowerCase();
  if (!id) return false;
  const starterIds = collectStarterPairIds(opts);
  return !starterIds.has(id);
}

export function recommendedStarterPairId(pair = getLanguagePair(), opts = {}) {
  const starterIds = collectStarterPairIds(opts);
  const base = String(baseCode(pair) || '').toLowerCase();
  const target = String(targetCode(pair) || '').toLowerCase();
  const reverse = target && base ? `${target}-${base}` : '';
  if (reverse && starterIds.has(reverse)) return reverse;
  const supported = getAllSupportedPairs() || [];
  const matching = supported.find((p) => starterIds.has(String(p?.id || '').toLowerCase())
    && (p?.base?.code === base || p?.target?.code === target || p?.base?.code === target));
  if (matching?.id) return matching.id;
  for (const id of starterIds) return id;
  return 'en-es';
}

export function starterPresetsForPair(pair = getLanguagePair()) {
  const base = String(baseCode(pair) || '').toLowerCase();
  if (STARTER_PRESETS_BY_BASE[base]) return STARTER_PRESETS_BY_BASE[base];
  const bName = baseName(pair);
  const tName = targetName(pair);
  return [
    {
      id: `${base || 'pair'}-a1-morning`,
      level: 'A1',
      title: `Morning coffee (${bName} → ${tName})`,
      summary: 'A short A1 daily-routine starter to weave right away.',
      text: 'Every morning I walk to the small bakery on the corner before the street gets busy. Warm bread sits near the window and the baker greets each neighbor by name.\n\nI buy a loaf and a cup of coffee, then sit by the park bench for ten quiet minutes before starting my day.',
    },
    {
      id: 'generic-a2-rain',
      level: 'A2',
      title: `Evening train in the rain (${bName} → ${tName})`,
      summary: 'An A2 narrative paragraph with clear everyday vocabulary.',
      text: 'When the evening rain began, commuters gathered under the station roof with dark umbrellas. I boarded the quiet local train and took a window seat.\n\nShop lights reflected along the wet streets outside, turning an ordinary ride home into a calm pause at the end of the afternoon.',
    },
    {
      id: 'generic-b1-reading',
      level: 'B1',
      title: `Why slow reading sticks (${bName} → ${tName})`,
      summary: 'A B1 short essay suited for richer weaving.',
      text: 'Even when short summaries are everywhere, a few uninterrupted paragraphs still teach more than a dozen quick headlines. Following one idea across a scene gives new words real context.\n\nWhen you return to those phrases a day later, the memory of the story helps the vocabulary surface naturally.',
    },
  ];
}

export function articleCard(article) {
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const known = Math.round((text.token_ratio || 0) * 100);
  const ratio = Math.round(targetRatioOf(article) * 100);
  const progress = article.progress || {};
  const band = coverage.band || 'immersion';
  const hasDeck = (text.types || 0) > 0 && known > 0;
  const langLabel = targetName();
  return `<article class="card" data-slug="${escapeHtml(article.slug)}">
    <a class="card-open" href="#/read/${encodeURIComponent(article.slug)}">
      <h3 dir="auto">${escapeHtml(article.title)}</h3>
      ${article.author ? `<div class="byline" dir="auto">${escapeHtml(article.author)}</div>` : ''}
      ${article.preview ? `<p class="preview" dir="auto">${escapeHtml(shortenText(article.preview, 90))}</p>` : ''}
      <div class="meta">
        <span class="chip">${ratio}% ${escapeHtml(langLabel)}</span>
        <span class="chip">${article.stats.words} words</span>
        ${article.level ? `<span class="chip" title="Estimated level of the ${escapeHtml(langLabel)}">${escapeHtml(article.level)}</span>` : ''}
        ${hasDeck ? `<span class="chip accent" title="${escapeHtml(coverage.advice || '')}">
          ${known}% of ${escapeHtml(langLabel)} known</span>` : ''}
        ${article.imported ? '<span class="chip imported">woven</span>' : ''}
        ${progress.completed ? '<span class="complete-tick">Read</span>' : ''}
      </div>
      ${hasDeck ? `<div class="bar thin band-${escapeHtml(band)}"
          role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(known, 100)}"
          aria-label="${escapeHtml(langLabel)} vocabulary known for ${escapeHtml(article.title)}"
          title="${known}% of the ${escapeHtml(langLabel)} words in this article are already in your deck">
        <i style="width:${Math.min(known, 100)}%" aria-hidden="true"></i></div>` : ''}
      ${!progress.completed && progress.position > 0.02
        ? `<div class="bar thin" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(progress.position * 100)}" aria-label="Reading progress for ${escapeHtml(article.title)}" title="Where you left off"><i style="width:${Math.round(progress.position * 100)}%" aria-hidden="true"></i></div>` : ''}
    </a>
    ${article.imported ? `<div class="card-foot">
      <button type="button" class="btn ghost xs danger-hover" data-remove-lesson="${escapeHtml(article.slug)}"
              aria-label="Remove ${escapeHtml(article.title)}"
              title="Delete this lesson file and its reading progress. Saved words stay in your deck.">Remove</button>
    </div>` : ''}
  </article>`;
}

export function libraryShelvesHtml(articles, query, sortKey, activeFilter = 'all') {
  if (!articles.length) {
    if (query) {
      return `<div class="empty"><h2>Nothing matches “${escapeHtml(query)}”</h2>
        <p>Searched titles, authors, sources, and levels.</p>
        <p style="margin-top:14px"><button type="button" class="btn ghost sm" id="library-search-clear">
          Clear the search</button></p></div>`;
    }
    return `<div class="empty"><h2>Nothing ${activeFilter === 'finished' ? 'finished' : 'matches this filter'}</h2>
      <p>${activeFilter === 'finished'
        ? 'Articles you mark as finished will collect here.'
        : 'Try switching back to All.'}</p></div>`;
  }

  if (sortKey !== 'recommended') {
    const ordered = sortArticles(articles, sortKey);
    return `<section class="shelf shelf-sorted">
      <div class="shelf-head"><h2>Sorted by ${escapeHtml(sortLabelFor(sortKey))}</h2>
        <span class="count">${ordered.length}</span></div>
      <div class="grid">${ordered.map(articleCard).join('')}</div>
    </section>`;
  }

  const shelves = new Map();
  for (const article of articles) {
    if (!shelves.has(article.shelf)) shelves.set(article.shelf, []);
    shelves.get(article.shelf).push(article);
  }
  return [...shelves].map(([shelf, group]) => `<section class="shelf">
      <div class="shelf-head"><h2>${escapeHtml(shelf)}</h2>
        <span class="count">${group.length}</span></div>
      <p class="shelf-desc">${escapeHtml(group[0].shelf_description || '')}</p>
      <div class="grid">${group.map(articleCard).join('')}</div>
    </section>`).join('');
}

export function onboardingStripHtml(candidate) {
  if (store.get('onboardingDismissed', false)) return '';
  const llmReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  const firstStepHtml = candidate
    ? `<a href="#/read/${encodeURIComponent(candidate.slug)}"><strong>Read a starter lesson</strong></a>
          <span class="small muted">Begin with light ${escapeHtml(targetName())} woven into ${escapeHtml(baseName())}.</span>`
    : `<strong>Weave your first ${escapeHtml(targetName())} lesson</strong>
          <span class="small muted">Pick an A1–B1 ${escapeHtml(baseName())} starter preset below or weave any article into ${escapeHtml(targetName())}.</span>`;
  return `<section class="onboarding-strip" id="onboarding-strip" aria-label="Getting started">
    <div class="onboarding-head">
      <span class="onboarding-kicker">Getting started</span>
      <div class="onboarding-actions">
        <button type="button" class="btn primary xs" id="onboarding-weave">+ Weave your own</button>
        ${llmReady ? '' : '<button type="button" class="btn ghost xs" id="onboarding-connect-ai">Connect an AI model</button>'}
        <button type="button" class="btn ghost xs" id="onboarding-dismiss" aria-label="Dismiss getting started guide">Dismiss</button>
      </div>
    </div>
    <ol class="onboarding-steps">
      <li>
        <span class="step-num">1</span>
        <div>
          ${firstStepHtml}
        </div>
      </li>
      <li>
        <span class="step-num">2</span>
        <div>
          <strong>Click any word to save</strong>
          <span class="small muted">Instant offline glosses build your personal deck as you read.</span>
        </div>
      </li>
      <li>
        <span class="step-num">3</span>
        <div>
          <a href="#/review"><strong>Spaced review</strong></a>
          <span class="small muted">Short review sessions lock words in for your next article.</span>
        </div>
      </li>
    </ol>
  </section>`;
}

export function featuredLessonHtml(article, allRead) {
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const known = Math.round((text.token_ratio || 0) * 100);
  const ratio = Math.round(targetRatioOf(article) * 100);
  const progress = article.progress || {};
  const band = coverage.band || 'immersion';
  const started = progress.position > 0.02 && !progress.completed;
  const hasDeck = (text.types || 0) > 0 && known > 0;
  const advice = coverage.advice || '';
  const langLabel = targetName();
  const heading = allRead ? 'Everything here is read'
    : started ? 'Pick up where you left off'
    : 'The next lesson';
  const note = allRead
    ? 'Nothing on the shelves is unread. This is a good one to come back to.'
    : started
      ? 'You were partway through this one, and a little further is a fair place to stop.'
      : `The first lesson here you have not opened. Its shelf says how much ${langLabel} it asks of you.`;
  return `<section class="library-feature" aria-labelledby="feature-title">
    <a class="cover" href="#/read/${encodeURIComponent(article.slug)}">
      <div>
        <h2 dir="auto">${escapeHtml(article.title)}</h2>
        ${article.author ? `<div class="byline" dir="auto">${escapeHtml(article.author)}</div>` : ''}
        <div class="cover-meta">
          <span>${ratio}% ${escapeHtml(langLabel)}</span>
          <span>${article.stats.words} words</span>
          ${article.level ? `<span>${escapeHtml(article.level)}</span>` : ''}
        </div>
      </div>
      ${article.preview ? `<p class="cover-quote" dir="auto">“${escapeHtml(shortenText(article.preview, 130))}”</p>` : '<span></span>'}
      <div class="cover-foot">
        ${hasDeck ? `<span class="chip">${known}% of the ${escapeHtml(langLabel)} known</span>` : '<span></span>'}
        ${progress.completed
          ? '<span class="complete-tick">Read</span>'
          : started
            ? `<span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(progress.position * 100)}" aria-label="Reading progress for ${escapeHtml(article.title)}" title="Where you left off"><i style="width:${Math.round(progress.position * 100)}%" aria-hidden="true"></i></span>`
            : ''}
      </div>
    </a>
    <div class="feature-side">
      <h2 id="feature-title">${heading}</h2>
      <p>${escapeHtml(note)}${advice ? ` ${escapeHtml(advice)}` : ''}</p>
      ${hasDeck ? `<div class="read-line">
        <span class="read-label">${known}% of the ${escapeHtml(langLabel)} known</span>
        <span class="bar band-${escapeHtml(band)}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(known, 100)}" aria-label="${escapeHtml(langLabel)} vocabulary known for ${escapeHtml(article.title)}" title="${escapeHtml(advice)}"><i style="width:${Math.min(known, 100)}%" aria-hidden="true"></i></span>
      </div>` : ''}
      <a class="btn primary" href="#/read/${encodeURIComponent(article.slug)}">${allRead ? 'Read it again' : 'Open the next lesson'}</a>
    </div>
  </section>`;
}

function starterPairDisplayName(pairId) {
  const match = (getAllSupportedPairs() || []).find((p) => String(p?.id || '').toLowerCase() === String(pairId || '').toLowerCase());
  return match ? pairLabel(match) : pairId;
}

export function emptyLibraryHtml(data) {
  const pair = getLanguagePair();
  const langLabel = targetName(pair);
  const bName = baseName(pair);
  const starterOpts = { articles: data?.articles };
  const zeroStarter = isZeroStarterPair(pair, starterOpts);
  const llmReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  const presets = starterPresetsForPair(pair);
  const starterPairId = recommendedStarterPairId(pair, starterOpts);
  const starterPairName = starterPairDisplayName(starterPairId);

  const introText = zeroStarter
    ? `${escapeHtml(pairLabel(pair))} does not include built-in starter lessons yet. Launch a curated ${escapeHtml(bName)} starter below to weave into ${escapeHtml(langLabel)}, or import any article, <code>.epub</code> chapter, or shared lesson file.`
    : `Weave any web article, <code>.epub</code> chapter, or pasted text into a bilingual lesson, or open a shared lesson file offline.`;

  const presetsHtml = `<div class="panel empty-starter-presets" data-zero-starter-presets="${zeroStarter ? '1' : '0'}" style="margin:20px auto 0;max-width:760px;text-align:start">
      <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:8px">
        <h2 style="margin:0;font-size:1rem">Starter presets for ${escapeHtml(pairLabel(pair))}</h2>
        <span class="small muted">A1–B1 · prefills the weave form</span>
      </div>
      <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px">
        ${presets.map((preset) => `
          <button type="button" class="card" data-starter-preset="${escapeHtml(preset.id)}" data-starter-level="${escapeHtml(preset.level)}" style="text-align:start;cursor:pointer;padding:12px">
            <div class="meta" style="margin-bottom:6px"><span class="chip">${escapeHtml(preset.level)}</span></div>
            <strong dir="auto" style="display:block;margin-bottom:4px">${escapeHtml(preset.title)}</strong>
            <span class="small muted" dir="auto">${escapeHtml(preset.summary)}</span>
          </button>`).join('')}
      </div>
    </div>`;

  const noAiFallbackHtml = llmReady ? '' : `<div class="panel empty-no-ai-fallback" style="margin:14px auto 0;max-width:760px;text-align:start">
      <p class="small" style="margin:0 0 10px"><strong>No AI model connected yet.</strong> Connect a model to weave ${escapeHtml(pairLabel(pair))} lessons, open a shared <code>.md</code> lesson offline, or switch to a pair with built-in starter lessons.</p>
      <div class="row">
        <button type="button" class="btn primary sm" id="empty-connect-ai">Connect an AI model</button>
        <button type="button" class="btn sm" data-empty-share-fallback="1">Open a shared lesson</button>
        <button type="button" class="btn ghost sm" data-switch-starter-pair="${escapeHtml(starterPairId)}">Try ${escapeHtml(starterPairName)} starters</button>
      </div>
    </div>`;

  return `
      ${data.words === 0 ? onboardingStripHtml(null) : ''}
      <div class="empty empty-library" data-empty-pair="${escapeHtml(pair?.id || '')}" data-zero-starter="${zeroStarter ? '1' : '0'}">
        <h1>Your ${escapeHtml(langLabel)} shelf is empty</h1>
        <p>${introText}</p>
        <div class="row empty-ctas">
          <button type="button" class="btn primary" id="empty-import">+ Weave a lesson</button>
          <button type="button" class="btn" id="empty-share">Open a shared lesson</button>
          <button type="button" class="btn ghost" id="empty-settings">Settings</button>
        </div>
        ${presetsHtml}
        ${noAiFallbackHtml}
      </div>`;
}

export function libraryToolbarHtml({ counts, libraryFilter, librarySort, libraryQuery }) {
  return `<div class="library-toolbar">
    <div class="row filter-row" role="group" aria-label="Filter articles">
      ${SHELF_FILTERS.map(([key, label]) => {
        const active = key === libraryFilter;
        return `
        <button type="button" class="choice sm ${active ? 'active' : ''}" data-filter="${escapeHtml(key)}" aria-pressed="${active ? 'true' : 'false'}">
          ${escapeHtml(label)} <span class="muted">${counts[key]}</span>
        </button>`;
      }).join('')}
    </div>
    <div class="library-tools">
      <span class="small muted" id="library-match" aria-live="polite"></span>
      <select id="library-sort" class="library-sort" aria-label="Sort lessons">
        ${SORT_OPTIONS.map(([key, label]) => `<option value="${escapeHtml(key)}" ${key === librarySort ? 'selected' : ''}>${escapeHtml(label)}</option>`).join('')}
      </select>
      <input type="search" id="library-search" class="library-search"
             placeholder="Search titles, authors, sources…" aria-label="Search the library"
             value="${escapeHtml(libraryQuery)}">
      <button type="button" class="btn ghost sm" id="btn-open-share"
              title="Open a shared lesson file (.md)">Open a shared lesson</button>
    </div>
  </div>`;
}

export function worthSavingPanelHtml(worthSaving, activeFilter) {
  if (!(worthSaving || []).length) return '';
  return `<div id="library-worth-wrap" ${activeFilter === 'all' ? '' : 'hidden'}><div class="panel worth">
      <h2>Words you keep looking up</h2>
      <p class="panel-sub">You have looked these up more than once and not saved them yet.
        That usually means they have not stuck.</p>
      <div class="row">
        ${worthSaving.map((word) => `<button type="button" class="btn sm" data-worth="${escapeHtml(word.lemma)}"
            data-gloss="${escapeHtml(word.gloss || '')}" data-term="${escapeHtml(word.term)}"
            data-context="${escapeHtml(word.context || '')}" data-slug="${escapeHtml(word.article_slug || '')}"
            title="Looked up ${word.times} times">
          <span ${targetTextAttrs()}>${escapeHtml(word.term)}</span> <span class="muted">${word.times}×</span></button>`).join('')}
      </div>
    </div></div>`;
}

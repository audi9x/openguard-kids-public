// Manually curated, fixed public domains. This is not a crawler or external classifier.
import { writeFile } from 'node:fs/promises';
const groups = {
  education: `hcmut.edu.vn hcmus.edu.vn hcmussh.edu.vn uit.edu.vn hcmiu.edu.vn uel.edu.vn vnuhcm.edu.vn vnu.edu.vn hanu.vn hust.edu.vn neu.edu.vn ftu.edu.vn hueuni.edu.vn udn.vn ctu.edu.vn tnu.edu.vn dlu.edu.vn qnu.edu.vn hcmue.edu.vn ou.edu.vn ueh.edu.vn tdtu.edu.vn duytan.edu.vn phenikaa-uni.edu.vn nlu.edu.vn ptit.edu.vn epu.edu.vn uet.vnu.edu.vn uit.edu.vn
    mit.edu harvard.edu stanford.edu yale.edu princeton.edu columbia.edu cornell.edu brown.edu dartmouth.edu upenn.edu duke.edu northwestern.edu uchicago.edu caltech.edu berkeley.edu ucla.edu ucsd.edu uci.edu ucdavis.edu ucsb.edu usc.edu cmu.edu gatech.edu purdue.edu illinois.edu umich.edu wisc.edu umn.edu psu.edu osu.edu washington.edu uoregon.edu oregonstate.edu colorado.edu utah.edu arizona.edu asu.edu utexas.edu tamu.edu rice.edu unc.edu ncsu.edu virginia.edu vt.edu ufl.edu fsu.edu miami.edu bu.edu bc.edu northeastern.edu tufts.edu nyu.edu rochester.edu rit.edu rpi.edu jhu.edu georgetown.edu gwu.edu nd.edu vanderbilt.edu emory.edu tulane.edu lsu.edu auburn.edu clemson.edu uconn.edu umass.edu rutgers.edu stonybrook.edu buffalo.edu syracuse.edu udel.edu umd.edu
    ox.ac.uk cam.ac.uk imperial.ac.uk ucl.ac.uk ed.ac.uk manchester.ac.uk bristol.ac.uk warwick.ac.uk gla.ac.uk leeds.ac.uk sheffield.ac.uk nottingham.ac.uk birmingham.ac.uk southampton.ac.uk york.ac.uk liverpool.ac.uk exeter.ac.uk durham.ac.uk kcl.ac.uk lse.ac.uk
    utoronto.ca ubc.ca mcgill.ca uwaterloo.ca ualberta.ca uottawa.ca queensu.ca mcmaster.ca uwo.ca uvic.ca
    unimelb.edu.au sydney.edu.au unsw.edu.au anu.edu.au monash.edu uq.edu.au adelaide.edu.au uwa.edu.au
    nus.edu.sg ntu.edu.sg smu.edu.sg hku.hk cuhk.edu.hk hkust.edu.hk u-tokyo.ac.jp kyoto-u.ac.jp kaist.ac.kr snu.ac.kr
    khanacademy.org wikipedia.org britannica.com code.org scratch.mit.edu coursera.org edx.org duolingo.com openstax.org gutenberg.org archive.org loc.gov si.edu nasa.gov esa.int` ,
  entertainment: `pbskids.org sesamestreet.org nick.com cartoonnetwork.com disney.com disneyjunior.com dreamworks.com pixar.com lego.com marvel.com dc.com spotify.com music.youtube.com youtube.com vimeo.com dailymotion.com soundcloud.com bandcamp.com netflix.com disneyplus.com crunchyroll.com twitch.tv peacocktv.com paramountplus.com` ,
  social: `facebook.com instagram.com tiktok.com snapchat.com reddit.com discord.com pinterest.com tumblr.com linkedin.com x.com threads.net bsky.app mastodon.social quora.com medium.com whatsapp.com telegram.org signal.org line.me viber.com zalo.me wechat.com` ,
  games: `roblox.com minecraft.net crazygames.com poki.com coolmathgames.com chess.com lichess.org itch.io steampowered.com gog.com epicgames.com ea.com ubisoft.com nintendo.com playstation.com xbox.com riotgames.com leagueoflegends.com valorant.com fortnite.com runescape.com jagex.com blizzard.com battle.net king.com supercell.com nianticlabs.com` ,
  'age-restricted': `paypal.com coinbase.com kraken.com robinhood.com`,
  unclassified: `github.com gitlab.com stackoverflow.com npmjs.com docker.com vercel.com supabase.com cloudflare.com aws.amazon.com azure.microsoft.com oracle.com ibm.com intel.com amd.com nvidia.com dell.com hp.com lenovo.com samsung.com lg.com sony.com canon.com nikon.com adobe.com figma.com notion.so dropbox.com box.com zoom.us slack.com atlassian.com` ,
};
const ageSources = {
  'u-tokyo.ac.jp': 'https://www.u-tokyo.ac.jp/',
  'paypal.com': 'https://www.paypal.com/us/legalhub/paypal/useragreement-full',
  'coinbase.com': 'https://www.coinbase.com/legal/user_agreement/united_states',
  'kraken.com': 'https://support.kraken.com/articles/201352206-verification-level-requirements',
  'robinhood.com': 'https://robinhood.com/us/en/support/articles/what-you-need-to-get-started/',
};
const rationales = {
  education: 'Cổng trường/viện, thư viện hoặc dịch vụ học tập công khai; phân loại theo mục đích chính, không chứng nhận mọi trang con phù hợp trẻ em.',
  entertainment: 'Nội dung nghe/xem, nhân vật hoặc sáng tạo giải trí; phụ huynh vẫn cần chọn nội dung phù hợp và SafeSearch không bảo đảm mọi nội dung.',
  social: 'Mạng xã hội hoặc giao tiếp do người dùng tạo nội dung; mặc định chặn với nhóm 6–11 tuổi.',
  games: 'Trò chơi, cửa hàng hoặc nhà phát hành game; mặc định chặn với nhóm 6–11 tuổi.',
  'age-restricted': 'Dịch vụ tài chính có yêu cầu tài khoản người trưởng thành theo nguồn first-party đã dẫn; không dùng website nội dung người lớn để kiểm thử.',
  unclassified: 'Website công nghệ/công cụ đa mục đích chưa gắn nhãn trẻ em; mặc định chặn, phụ huynh có thể cho phép riêng.',
};
const entries = [];
const seen = new Set();
for (const [category, names] of Object.entries(groups)) {
  for (const hostname of names.trim().split(/\s+/)) {
    if (seen.has(hostname)) continue;
    seen.add(hostname);
    entries.push({ hostname, category, synthetic: false, source: ageSources[hostname] || `https://${hostname}/`, rationale: rationales[category] });
  }
}
const catalog = { version: 2, curated_on: '2026-11-15', method: 'Manually selected static public first-party domains, broad service-purpose categories. Reachability evidence is separate; DNS/HTTP success does not certify all content as child-safe.',
  categories: Object.keys(groups), default_ages: { minimum: 6, maximum: 11, blocked_categories: ['social', 'games', 'age-restricted', 'unclassified'], safe_search: true },
  exemptions: { always_allowed: ['tongdai111.vn'], school_domains: 'Configured school hostname and its subdomains take priority; catalog is not a replacement for those exemptions.' }, entries };
await writeFile('supabase/functions/_shared/website-classification.json', JSON.stringify(catalog, null, 2));
console.log('Fixed real-domain catalog: ' + entries.length + ' unique hostnames in six categories.');

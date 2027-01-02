/* Diagnostics the ABI publishes from the WiFi worker, for the WCN6750 AHB
 * backend.
 *
 * The ath12k image defines these four in nw_wifi.c against ath12k structures
 * (ath12k_dp_link_peer_get_sta_rate_info_stats, struct ath11k_device_dp_stats,
 * the WMI extended-stats request). This ath11k tree has neither the peer-rate
 * helper nor the tx completion counters, so the same ABI names report what the
 * rings and the station status really hold:
 *
 *  - ring_state: every ring the host fills or empties, with free entries;
 *  - rx_state: error/refill/destination-ring occupancy and the delivered counts;
 *  - tx_reasons: transmit-completion ring occupancy (no release-reason table in
 *    this tree);
 *  - link_state: frequency, signal and channel count from the cached status,
 *    plus the associated station's negotiated PHY/width and the last transmit
 *    rate the driver recorded in ath11k's station entry. Read-only: called on
 *    the LX worker only. */
#include "lx_plat.h"
#include <net/mac80211.h>
#include "core.h"
#include "dp.h"
#include "dp_tx.h"
#include "hal.h"
#include "nw_abi.h"
#include "nw_mainline.h"

extern struct net_device *nw_cfg80211_primary(void);
unsigned nw_rx_backlog(void);
unsigned nw_rx_dropped(void);

static struct ath11k_base *primary_ab(void)
{
	struct net_device *dev = nw_cfg80211_primary();
	if (!dev || !dev->ieee80211_ptr)
		return 0;
	struct ieee80211_hw *hw = wiphy_to_ieee80211_hw(dev->ieee80211_ptr->wiphy);
	struct ath11k *ar = hw ? hw->priv : 0;
	return ar ? ar->ab : 0;
}

/* Entries a ring holds for its consumer (dst: waiting for the host; src: free
 * for the host to fill); -1 for a ring that was never set up. */
static int ring_count(struct ath11k_base *ab, const struct dp_srng *r, int dst)
{
	if (!r->vaddr)
		return -1;
	struct hal_srng *s = &ab->hal.srng_list[r->ring_id];
	if (!s->initialized)
		return -1;
	spin_lock_bh(&s->lock);
	int n = dst ? ath11k_hal_srng_dst_num_free(ab, s, true)
	            : ath11k_hal_srng_src_num_free(ab, s, true);
	spin_unlock_bh(&s->lock);
	return n;
}

void nw_wifi_ring_state(char *b, int n)
{
	struct ath11k_base *ab = primary_ab();
	b[0] = 0;
	if (!ab)
		return;
	struct ath11k_dp *dp = &ab->dp;
	struct ath11k *ar = ath11k_ab_to_ar(ab, 0);
	snprintf(b, n, "exc %d rel %d st %d dmaerr %d/%d txc %d/%d/%d; free mon %d mac %d/%d idle %d; queued %u dropped %u",
	         ring_count(ab, &dp->reo_except_ring, 1), ring_count(ab, &dp->rx_rel_ring, 1),
	         ring_count(ab, &dp->reo_status_ring, 1),
	         ring_count(ab, &ar->dp.rxdma_err_dst_ring[0], 1), ring_count(ab, &ar->dp.rxdma_err_dst_ring[1], 1),
	         ring_count(ab, &dp->tx_ring[0].tcl_comp_ring, 1), ring_count(ab, &dp->tx_ring[1].tcl_comp_ring, 1),
	         ring_count(ab, &dp->tx_ring[2].tcl_comp_ring, 1),
	         ring_count(ab, &ar->dp.rx_mon_status_refill_ring[0].refill_buf_ring, 0),
	         ring_count(ab, &ar->dp.rx_mac_buf_ring[0], 0), ring_count(ab, &ar->dp.rx_mac_buf_ring[1], 0),
	         ring_count(ab, &dp->wbm_idle_ring, 0), nw_rx_backlog(), nw_rx_dropped());
}

void nw_wifi_rx_state(char *b, int n)
{
	struct ath11k_base *ab = primary_ab();
	b[0] = 0;
	if (!ab)
		return;
	struct ath11k_dp *dp = &ab->dp;
	struct ath11k *ar = ath11k_ab_to_ar(ab, 0);
	int o = 0;
	o += snprintf(b + o, n - o, "refill free %d; waiting",
	              ring_count(ab, &ar->dp.rx_refill_buf_ring.refill_buf_ring, 0));
	for (int i = 0; i < DP_REO_DST_RING_MAX && o < n; i++)
		o += snprintf(b + o, n - o, " %d", ring_count(ab, &dp->reo_dst_ring[i], 1));
	o += snprintf(b + o, n - o, "; mon status %d; queued %u, dropped %u",
	              ring_count(ab, &ar->dp.rx_mon_status_refill_ring[0].refill_buf_ring, 0),
	              nw_rx_backlog(), nw_rx_dropped());
}

/* No release-reason table exists in this tree; the completion rings are what
 * says whether the firmware is returning transmit buffers. */
void nw_wifi_tx_reasons(char *b, int n)
{
	struct ath11k_base *ab = primary_ab();
	b[0] = 0;
	if (!ab)
		return;
	struct ath11k_dp *dp = &ab->dp;
	int o = snprintf(b, n, "comp free");
	for (int i = 0; i < DP_TCL_NUM_RING_MAX && o < n; i++)
		o += snprintf(b + o, n - o, " %d", ring_count(ab, &dp->tx_ring[i].tcl_comp_ring, 1));
	if (o < n)
		snprintf(b + o, n - o, "; frames %u", nw_wifi_stats.frames);
}

static unsigned sta_width_mhz(enum ieee80211_sta_rx_bandwidth bw)
{
	switch (bw) {
	case IEEE80211_STA_RX_BW_320: return 320;
	case IEEE80211_STA_RX_BW_160: return 160;
	case IEEE80211_STA_RX_BW_80: return 80;
	case IEEE80211_STA_RX_BW_40: return 40;
	default: return 20;
	}
}

static enum rate_info_bw width_to_rate_bw(unsigned width)
{
	switch (width) {
	case 320: return RATE_INFO_BW_320;
	case 160: return RATE_INFO_BW_160;
	case 80: return RATE_INFO_BW_80;
	case 40: return RATE_INFO_BW_40;
	default: return RATE_INFO_BW_20;
	}
}

static u8 sta_phy(const struct ieee80211_link_sta *ls)
{
	if (ls->he_cap.has_he)
		return NW_PHY_HE;
	if (ls->vht_cap.vht_supported)
		return NW_PHY_VHT;
	if (ls->ht_cap.ht_supported)
		return NW_PHY_HT;
	return NW_PHY_LEGACY;
}

static const char *phy_name(u8 phy)
{
	switch (phy) {
	case NW_PHY_HE: return "11ax";
	case NW_PHY_VHT: return "11ac";
	case NW_PHY_HT: return "11n";
	case NW_PHY_LEGACY: return "legacy";
	default: return "?";
	}
}

/* No transmit-rate report yet (an idle link): state the highest rate the
 * negotiated mode, width and stream count allow. The first data PPDU replaces
 * this with what the firmware actually used. */
static void fallback_rate(u8 phy, unsigned width, unsigned nss, struct rate_info *ri)
{
	memset(ri, 0, sizeof(*ri));
	if (!nss)
		nss = 1;
	ri->nss = nss;
	ri->bw = width_to_rate_bw(width);
	switch (phy) {
	case NW_PHY_HE:
		ri->flags = RATE_INFO_FLAGS_HE_MCS;
		ri->mcs = 11;
		ri->he_gi = NL80211_RATE_INFO_HE_GI_0_8;
		break;
	case NW_PHY_VHT:
		ri->flags = RATE_INFO_FLAGS_VHT_MCS;
		ri->mcs = 9;
		break;
	case NW_PHY_HT:
		ri->flags = RATE_INFO_FLAGS_MCS;
		ri->mcs = 7 + 8 * (nss - 1);
		break;
	default:
		ri->legacy = 540;
		break;
	}
}

void nw_wifi_link_state(char *text, int size)
{
	struct nw_wifi_status state;
	nw_wifi_status_get(&state);
	text[0] = 0;
	if (state.state != NW_STA_UP)
		return;

	struct net_device *dev = nw_cfg80211_primary();
	struct ieee80211_hw *hw = dev && dev->ieee80211_ptr
		? wiphy_to_ieee80211_hw(dev->ieee80211_ptr->wiphy) : 0;
	struct rate_info rate = {};
	u8 phy = 0, mcs = 0, nss = 0, ap_nss = 0;
	unsigned width = 0, gi = 0;
	bool have_sta = false, have_txrate = false;

	if (hw) {
		rcu_read_lock();
		struct ieee80211_sta *sta = ieee80211_find_sta_by_ifaddr(hw, state.bssid, dev->dev_addr);
		if (sta) {
			struct ieee80211_link_sta *ls = &sta->deflink;
			struct ath11k_sta *arsta = ath11k_sta_to_arsta(sta);

			have_sta = true;
			phy = sta_phy(ls);
			width = sta_width_mhz(ls->bandwidth);
			/* The peer's rx_nss counts the AP's advertised streams; the
			 * driver's peer_nss is clamped to our own chains and is the right
			 * fallback stream count for the negotiated link. */
			nss = arsta->peer_nss ? arsta->peer_nss : (ls->rx_nss ? ls->rx_nss : 1);
			ap_nss = ls->rx_nss ? ls->rx_nss : 1;
			rate = arsta->txrate;
			if (!rate.flags && !rate.legacy)
				rate = arsta->last_txrate;
			have_txrate = rate.flags || rate.legacy;
		}
		rcu_read_unlock();
	}
	if (!have_sta) {
		snprintf(text, size, "freq %u rssi %d channels %u", state.freq_mhz, state.signal_dbm, state.channels);
		return;
	}
	if (!have_txrate)
		fallback_rate(phy, width, nss, &rate);

	if (rate.flags & RATE_INFO_FLAGS_HE_MCS) {
		mcs = rate.mcs;
		if (rate.nss)
			nss = rate.nss;
		if (rate.he_gi == NL80211_RATE_INFO_HE_GI_1_6)
			gi = 1600;
		else if (rate.he_gi == NL80211_RATE_INFO_HE_GI_3_2)
			gi = 3200;
		else
			gi = 800;
	} else if (rate.flags & RATE_INFO_FLAGS_VHT_MCS) {
		mcs = rate.mcs;
		if (rate.nss)
			nss = rate.nss;
		gi = (rate.flags & RATE_INFO_FLAGS_SHORT_GI) ? 400 : 800;
	} else if (rate.flags & RATE_INFO_FLAGS_MCS) {
		mcs = rate.mcs;   /* HT encodes the stream count above MCS bit 2 */
		nss = rate.nss ? rate.nss : ((rate.mcs >> 3) + 1);
		gi = (rate.flags & RATE_INFO_FLAGS_SHORT_GI) ? 400 : 800;
	} else {
		mcs = 0;
		nss = 1;
		gi = 0;
	}

	unsigned bitrate = cfg80211_calculate_bitrate(&rate);
	nw_mainline_rate_update(state.bssid, bitrate, phy, width, mcs, nss, gi, ap_nss);

	snprintf(text, size, "freq %u rssi %d %s %u MHz mcs %u nss %u gi %u tx %u.%u Mbps%s",
	         state.freq_mhz, state.signal_dbm, phy_name(phy), width, mcs, nss, gi,
	         bitrate / 10, bitrate % 10, have_txrate ? "" : " (cap)");
}

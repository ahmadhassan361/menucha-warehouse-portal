import api from '@/lib/api';

export interface CancelledPickedItem {
  id: number;
  sku: string;
  title: string;
  qty_picked: number;
  image_url?: string | null;
}

export interface CancelledOrder {
  id: number;
  number: string;
  customer_name: string;
  cancelled_at: string | null;
  /** 'shipstation' when the cancellation came from ShipStation, 'manual' otherwise */
  cancellation_source: string;
  cancellation_source_label: string;
  /** Whether the website has been told this order was cancelled */
  website_cancel_state?: '' | 'pending' | 'sent' | 'refused' | 'failed';
  website_cancel_label?: string;
  /** Why the website refused, shown to staff verbatim */
  website_cancel_detail?: string;
  website_cancel_at?: string | null;
  nothing_to_ship?: boolean;
  bin_label?: string | null;
  bin_kind?: 'shared' | 'carton' | null;
  /** True while picked stock is still sitting in the bin waiting to go back */
  restock_required: boolean;
  restock_done_at: string | null;
  restock_done_by: string | null;
  picked_units: number;
  picked_items: CancelledPickedItem[];
}

export const cancelledOrdersService = {
  async getCancelledOrders(params?: {
    restock?: 'pending' | 'done';
    search?: string;
  }): Promise<CancelledOrder[]> {
    const response = await api.get('/orders/cancelled', { params });
    return response.data;
  },

  /** Confirm the picked stock went back on the shelf, which frees the bin */
  async confirmRestock(orderId: number) {
    const response = await api.post(`/orders/${orderId}/confirm-restock`, {});
    return response.data;
  },
};

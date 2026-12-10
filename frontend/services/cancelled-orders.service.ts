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

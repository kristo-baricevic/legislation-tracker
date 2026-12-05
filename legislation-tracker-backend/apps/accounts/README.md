# Accounts and tracking

The web client signs in with email using the Django session endpoints under `/api/auth/session/`. The API issues JWTs in HttpOnly cookies. The dashboard derives interests from explicit bill, topic and representative follows.

```python
from apps.accounts.models import TrackedBill

bill_ids = TrackedBill.objects.filter(user_id=user.pk).values_list("bill_id", flat=True)
```

Tracking endpoints under `/api/tracking/` serve membership, the feed, personalized recommendations and dismissals. Settings endpoints keep provider credentials and model selection scoped to the user requesting enhancement.

[Authentication routes](../../config/urls.py) · [Tracking routes](urls.py) · [Recommendation algorithm](../../../docs/recommendations/README.md)

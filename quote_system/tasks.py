import requests
from django.http import JsonResponse
from django.tasks import task

from quote_system.models import Customer


@task
def sync_customer_database():
    """Task for syncing customer list from the legacy DB endpoint to the local DB"""

    php_url = "https://students.cs.niu.edu/~z1880434/csci467-legacy-api/csci467-legacy-api/get_all_customers.php"

    try:
        response = requests.get(
            php_url, timeout=10
        )  # Send a get request to the PHP endpoint
        response.raise_for_status()  # Check for an HTTP error, stop execution immediately so an error response is not returned as a JSON to the app
        customers = (
            response.json()
        )  # Customer list from PHP endpoint is returned as a JSON
    except (
        requests.RequestException,
        ValueError,
    ) as e:  # Catch a 404,500, and/or malformed JSON file
        return JsonResponse(
            {"error": str(e)}, status=502
        )  # Return a 502 bad gateway to indicate the server sent bad information or failed

    for customer in customers:
        Customer.objects.update_or_create(  # Update a customer record or create one if none exists
            id=customer["id"],  # Search customers by this
            defaults={
                "name": customer["name"],
                "city": customer["city"],
                "street": customer["street"],
                "contact": customer["contact"],
            },
        )

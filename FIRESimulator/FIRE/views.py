from django.db.models import F
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.forms import AuthenticationForm
from django.contrib import messages
from django.db import IntegrityError
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpResponse, Http404, HttpResponseBadRequest, HttpResponseNotAllowed, JsonResponse
from django.views.decorators.http import require_POST, require_safe, require_http_methods
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
import logging
import json
logger = logging.getLogger(__name__)
import copy
import uuid

from .models import Plan, Feedback, Profile, user_is_premium
from django.conf import settings
from django.utils import timezone
from .forms import CommunityProfileForm, CreateUserForm, FeedbackForm, PlanForm, EditPlanForm
from .engine import PlanObject
from .plan_input import saveplan, savequickplan, savequickedit, quick_values, MAX_CUSTOM_ACCOUNTS
from .emails import welcome_email
from .articles import ARTICLES, ARTICLES_BY_SLUG
from . import emails
from . import auth_flows, billing, pdf_report
from .ratelimit import ratelimit
from lab import connections
from lab.models import PlaidConnection

import math
import csv

def about(request):
    return render(request, 'FIRE/about.html')

def learn_index(request):
    return render(request, 'FIRE/learn_index.html', {'articles': ARTICLES})

def learn_article(request, slug):
    article = ARTICLES_BY_SLUG.get(slug)
    if article is None:
        raise Http404
    others = [a for a in ARTICLES if a['slug'] != slug]
    return render(request, 'FIRE/learn_article.html', {'article': article, 'others': others})

def fire_calculator(request):
    return render(request, 'FIRE/calculator_fire.html')

def coast_fire_calculator(request):
    return render(request, 'FIRE/calculator_coast.html')

LEGAL_CONTEXT = {
    'effective_date': 'January 1, 2026',
    'company_name': 'michifi',
    'contact_email': 'hello@michifi.com',
    'governing_law': 'Colorado, USA',
}

def privacy(request):
    return render(request, 'FIRE/privacy.html', LEGAL_CONTEXT)

def terms(request):
    return render(request, 'FIRE/terms.html', LEGAL_CONTEXT)

FAQ_SECTIONS = [
    ('Financial independence basics', [
        ('What is financial independence (FI) and FIRE?',
         'Financial independence means your investments can cover your living expenses without needing a paycheck. FIRE stands for "Financial Independence, Retire Early": saving aggressively so you can reach that point years or decades before a traditional retirement age.'),
        ('What is my FI number (Magic Number)?',
         'Your FI number, which michifi calls the Magic Number, is the net worth you need to support your lifestyle indefinitely. It is your annual recurring expenses divided by the safe withdrawal rate. With the 4% rule that is 25 times your yearly expenses, so $40,000 of yearly spending needs about $1,000,000.'),
        ('What is the 4% rule?',
         'The 4% rule is a guideline from historical market research suggesting you can withdraw about 4% of your portfolio in the first year of retirement, then adjust for inflation, with a high chance the money lasts around 30 years. It is a rule of thumb, not a guarantee, and people retiring very early often choose a lower rate.'),
        ('What is Coast FI?',
         'Coast FI is the point where your current investments, left to grow with no further contributions, will reach your Magic Number by your target retirement age. Once you are there you only need to earn enough to cover current expenses. michifi shows the age you reach Coast FI on the dashboard.'),
        ('What are Lean FIRE and Fat FIRE?',
         'Lean FIRE means retiring early on a frugal budget, while Fat FIRE means retiring early with a comfortable or generous budget. The difference is simply your annual expenses, so you can model either by changing the expense amounts in your plan.'),
    ]),
    ('Using michifi', [
        ('How does the michifi survey work?',
         'You answer four short steps: personal details such as current and retirement age, income, expenses, and savings and investment accounts. michifi then builds a year-by-year projection of your net worth and compares it to your Magic Number to estimate the age you can reach financial independence.'),
        ('Should I enter income before or after tax?',
         'Enter income before tax. By default michifi estimates your yearly US federal, Social Security, Medicare and state taxes from your total income, then uses the take-home amount to work out how much you can save. You can turn that off and enter your own tax rate for each income instead.'),
        ('How are my savings and investments projected?',
         'Each account grows once per year at the rate of return you enter. Your yearly savings are allocated across accounts using the savings method you choose (Simple or Recommended, plus Custom with Premium), and any employer match is added on top of your own contributions.'),
        ('Does michifi account for inflation and taxes?',
         'Yes. The Life Plan grows spending and income with the rates you enter and estimates yearly US federal, payroll and state taxes, including taxes on retirement withdrawals and required minimum distributions. Changes to tax law are not modeled. See the Assumptions and Disclaimer page for the full list.'),
        ('How accurate are the projections?',
         'Projections are only as good as the numbers you enter. The Life Plan runs your plan at each account\'s average return and also runs 1,000 randomised markets (Monte Carlo) to show a range of outcomes and the chance your money lasts, so real results will differ. Use Life Plan > Scenario Planning to compare different assumptions.'),
        ('What are withdrawal preferences?',
         'In the Life Plan you can choose which accounts cover spending before and after you reach financial independence, and whether required minimum distributions from tax-deferred accounts are taken. The charts, tax figures and success rate all follow those choices.'),
        ('Can I compare different scenarios?',
         'Yes. Premium and Connected members can copy their main plan under Life Plan > Scenario Planning, change inputs, and compare the results without changing the main plan.'),
    ]),
    ('Your account and privacy', [
        ('Do I need an account to use michifi?',
         'You can explore the site without an account, but you need a free account to save and revisit your plans. You can sign up with your email address or with Google.'),
        ('Is my financial data private?',
         'Your plan data is tied to your account and is never sold. You can enter every balance manually. If you have Connected, you can optionally link an institution through Plaid. michifi stores the latest balance snapshot, not your bank password, holdings or transaction history. See the Privacy Policy for details.'),
        ('How do I delete my account or plans?',
         'You can delete individual plans from My Plans. To permanently delete your account and all saved plans, open My Account and use the Delete account section at the bottom, which asks you to type your email to confirm.'),
    ]),
    ('Subscriptions, billing and downloads', [
        ('What is included in Premium?',
         'Premium lets you create more plans and unlocks CSV and PDF downloads. The CSV is a spreadsheet of your year-by-year projection and the PDF is a polished report of your dashboard you can save or share.'),
        ('How does Connected differ from Premium?',
         'Connected includes Premium and lets you link supported institutions through Plaid. You can refresh all linked balances together once every seven days. Use Copy once to save a snapshot in a plan, or Keep in sync to update that plan amount when you refresh. Disconnecting leaves your saved plan amounts in place.'),
        ('How much does Premium cost and how do I pay?',
         'Premium is available as a monthly or yearly subscription. Payments are handled securely by Stripe, and we never see or store your card details.'),
        ('How do I cancel Premium?',
         'Open My Account and choose Manage billing to cancel, update your card or download invoices. You keep Premium until the end of the period you have paid for, and your plans are never deleted when a subscription ends.'),
        ('Is michifi financial advice?',
         'No. michifi is an educational projection tool and is not financial, tax or investment advice. Consider speaking with a licensed professional before making major financial decisions.'),
    ]),
]


def faq(request):
    items = [{'q': q, 'a': a} for _, qs in FAQ_SECTIONS for q, a in qs]
    schema = {
        '@context': 'https://schema.org',
        '@type': 'FAQPage',
        'mainEntity': [
            {'@type': 'Question', 'name': i['q'],
             'acceptedAnswer': {'@type': 'Answer', 'text': i['a']}}
            for i in items
        ],
    }
    sections = [{'title': t, 'items': [{'q': q, 'a': a} for q, a in qs]} for t, qs in FAQ_SECTIONS]
    schema_json = json.dumps(schema).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    return render(request, 'FIRE/faq.html', {'sections': sections, 'faq_schema_json': schema_json})


def robots_txt(request):
    site = settings.SITE_URL.rstrip('/')
    body = (
        'User-agent: *\n'
        'Allow: /\n'
        f'Sitemap: {site}/sitemap.xml\n'
    )
    return HttpResponse(body, content_type='text/plain')


def sitemap_xml(request):
    site = settings.SITE_URL.rstrip('/')
    names = ['landing', 'learn', 'fire_calculator', 'coast_fire_calculator', 'faq', 'about', 'privacy', 'terms', 'signupuser', 'loginuser', 'feedback']
    paths = [reverse(n) for n in names] + [reverse('learn_article', args=[a['slug']]) for a in ARTICLES]
    urls = ''.join(f'<url><loc>{site}{p}</loc></url>' for p in paths)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    return HttpResponse(xml, content_type='application/xml')

def not_found(request, exception=None):
    return render(request, 'FIRE/404.html', status=404)

def server_error(request):
    return render(request, 'FIRE/500.html', status=500)

def _is_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False

def _can_access_plan(request, plan):
    # Unowned (anonymous) plans stay reachable by their unguessable UUID
    return plan.user is None or plan.user == request.user

def _post_signup_redirect(destination):
    account = reverse('myaccount')
    targets = {'upgrade': account + '#premium', 'connected': account + '#connected',
               account + '?section=premium': account + '#premium',
               account + '?section=connected': account + '#connected',
               account: account, reverse('community_profile'): reverse('community_profile')}
    return redirect(targets.get(destination, 'lab_home' if settings.LAB_ENABLED else 'userplans'))

def _create_account(request, plan=None):
    """Shared signup logic; returns (redirect_response, None) or (None, error_response)."""
    form = CreateUserForm(request.POST)
    template = 'FIRE/signupuser.html'
    if request.POST.get('password1') != request.POST.get('password2'):
        return None, render(request, template, {'form': form, 'error': 'Passwords did not match.'})
    email = (request.POST.get('email') or '').strip()
    if email and User.objects.filter(email__iexact=email).exists():
        return None, render(request, template, {'form': form, 'error': 'Email provided is already associated with an account.'})
    if not form.is_valid():
        errors = " ".join(e for errs in form.errors.values() for e in errs)
        return None, render(request, template, {'form': form, 'error': errors})
    try:
        user = form.save()
    except IntegrityError:
        return None, render(request, template, {'form': form, 'error': 'Please try again.'})
    if plan is not None:
        plan.user = user
        plan.save()
    login(request, user)
    messages.success(request, "User created successfully! Check your email to confirm your address.")
    welcome_email(user)
    auth_flows.send_verification_email(user)
    return _post_signup_redirect(request.GET.get('next')), None
def verify_email(request, token):
    user = auth_flows.read_verification_token(token)
    if user is None:
        messages.error(request, "That confirmation link is invalid or has expired. Request a new one from My Account.")
        return redirect('myaccount' if request.user.is_authenticated else 'loginuser')
    profile, _ = Profile.objects.get_or_create(user=user)
    profile.email_verified = True
    profile.save(update_fields=['email_verified'])
    messages.success(request, "Thanks! Your email address is confirmed.")
    return redirect('myaccount' if request.user.is_authenticated else 'loginuser')

@login_required
@require_POST
@ratelimit('resend', 5, 3600)
def resend_verification(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if profile.email_verified:
        messages.info(request, "Your email is already confirmed.")
    elif not request.user.email:
        messages.warning(request, "Add an email address first.")
    elif auth_flows.send_verification_email(request.user):
        messages.success(request, f"Confirmation email sent to {request.user.email}.")
    else:
        messages.error(request, "We couldn't send the email right now. Please try again later.")
    return redirect(request.POST.get('next') if request.POST.get('next', '').startswith('/') and not request.POST.get('next', '').startswith('//') else 'myaccount')

# USER: Google sign-in
def google_login(request):
    if not auth_flows.google_enabled():
        messages.warning(request, "Google sign-in isn't configured on this site.")
        return redirect('loginuser')
    state = auth_flows.new_state()
    request.session['google_state'] = state
    request.session['google_destination'] = request.GET.get('next')
    plan_id = request.GET.get('plan')
    if plan_id and _is_uuid(plan_id):
        request.session['google_plan'] = plan_id
    else:
        request.session.pop('google_plan', None)
    return redirect(auth_flows.google_authorize_url(state))

def google_callback(request):
    expected = request.session.pop('google_state', None)
    plan_id = request.session.pop('google_plan', None)
    destination = request.session.pop('google_destination', None)
    if not expected or request.GET.get('state') != expected or not request.GET.get('code'):
        messages.error(request, "Google sign-in was cancelled or could not be verified.")
        return redirect('loginuser')
    info = auth_flows.fetch_google_profile(request.GET['code'])
    if info is None:
        messages.error(request, "Google sign-in failed. Make sure your Google email is verified and try again.")
        return redirect('loginuser')

    email = info['email'].strip()
    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        user = User.objects.create_user(
            username=auth_flows.unique_username(email),
            email=email,
            first_name=(info.get('given_name') or '')[:150],
        )
        user.set_unusable_password()
        user.save()
        welcome_email(user)
    elif not user.is_active:
        messages.error(request, "This account is disabled.")
        return redirect('loginuser')
    profile, _ = Profile.objects.get_or_create(user=user)
    if not profile.email_verified:
        # An unverified account may have been registered by someone else with this address; drop any password it had
        if user.has_usable_password():
            user.set_unusable_password()
            user.save(update_fields=['password'])
            messages.info(request, "For security your old password was cleared. Use 'Forgot your password?' to set a new one.")
        profile.email_verified = True
        profile.save(update_fields=['email_verified'])
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    if plan_id:
        plan = Plan.objects.filter(pk=plan_id, user__isnull=True).first()
        if plan is not None:
            plan.user = user
            plan.save()
    messages.success(request, "Signed in with Google.")
    return _post_signup_redirect(destination)

# USER: Signup email availability (used for inline validation)
@ratelimit('checkemail', 30, 600, methods=('GET',))
def check_email(request):
    email = (request.GET.get('email') or '').strip()
    taken = bool(email) and User.objects.filter(email__iexact=email).exists()
    return JsonResponse({'available': not taken})

# LANDING PAGE
LANDING_FAQ = [
    ("What is FIRE?", "Financial Independence, Retire Early: saving enough that investment returns can cover your spending."),
    ("What is Coast FI?", "The age at which you can stop contributing and still reach your FI number through growth alone."),
    ("What is the 4% rule?", "A guideline that you can withdraw about 4% of your portfolio per year, so your FI number is roughly 25x annual spending."),
    ("Do I need to link a bank account?", "No. You enter your numbers manually and can delete your data at any time from My Account."),
]

def _life_plan_usage(user):
    from lab.views import scenario_limit
    return user.lab_scenarios.count(), scenario_limit(user)


def _lab_context(request):
    """Lab data shared by the home page and My Plans & Labs."""
    if not settings.LAB_ENABLED:
        return {}
    from lab import starters
    ctx = {'lab_starters': starters.STARTERS}
    if request.user.is_authenticated:
        owned, limit = _life_plan_usage(request.user)
        ctx.update({'lab_count': owned, 'lab_limit': limit, 'lab_at_limit': owned >= limit})
    return ctx

def landing(request):
    context = {
        'faq': LANDING_FAQ,
        'premium_plan_limit': MAX_USER_PLANS,
        'premium_intervals': billing.available_intervals() if settings.STRIPE_ENABLED else [],
    }
    context.update(_lab_context(request))
    if settings.LAB_ENABLED:
        from lab.demo import demo_data
        context['demo_data'] = demo_data()
    if request.user.is_authenticated:
        plans = Plan.objects.filter(user=request.user).order_by('-id')
        latest = plans.first()
        latest_life = request.user.lab_scenarios.filter(is_alternate=False).first() if settings.LAB_ENABLED else None
        if latest_life:
            from lab.views import state as lab_state
            res = lab_state(latest_life)['results']
            context.update({
                'latest_life_plan': latest_life,
                'latest_life_fi_age': res.get('fi_age'),
                'latest_life_success': res.get('success_pct'),
                'life_item_count': latest_life.items.count(),
            })
        elif latest:
            fi = _summarize(latest)
            context.update({
                'latest_plan': latest,
                'latest_fi_age': fi.fi_age if fi else None,
                'latest_funded': fi.funded_percent if fi else None,
            })
        count = plans.count()
        context['plan_count'] = count
        context['at_limit'] = not user_is_premium(request.user) and count >= settings.FREE_PLAN_LIMIT
    return render(request, 'FIRE/landing.html', context)

# USER: Signup
@ratelimit('signup', 10, 3600)
def signupuser(request):
    if request.method == "GET":
        return render(request, 'FIRE/signupuser.html', {'form':CreateUserForm()})
    response, error = _create_account(request)
    return response or error

# USER: Signup & Save Plan            
@ratelimit('signup', 10, 3600)
def signupsave(request, plan_id):
    plan = get_object_or_404(Plan, pk=plan_id)
    if plan.user is not None:
        messages.warning(request, "This plan already belongs to an account.")
        return redirect('loginuser')
    if request.method == "GET":
        return render(request, 'FIRE/signupuser.html', {'form':CreateUserForm(), 'plan': plan})
    response, error = _create_account(request, plan)
    return response or error

# USER: Login
@ratelimit('login', 10, 600)
def loginuser(request):
    if request.method == "GET":
        if request.user.is_authenticated:
            return _post_signup_redirect(request.GET.get('next'))
        else:
            return render(request, 'FIRE/loginuser.html', {'form':AuthenticationForm()})
    else:
        identifier = (request.POST.get('email') or request.POST.get('username') or '').strip()
        match = User.objects.filter(email__iexact=identifier).first() or User.objects.filter(username__iexact=identifier).first()
        user = authenticate(request, username=match.username if match else identifier, password=request.POST.get('password'))
        if user is None:
            return render(request, 'FIRE/loginuser.html', {'form':AuthenticationForm(), 'error': "Email and password did not match."})
        else:
            login(request, user)
            messages.success(request, "Logged in successfully!")
            return _post_signup_redirect(request.GET.get('next'))

# USER: Logout     
@login_required
def logoutuser(request):
    if request.method == "POST":
        logout(request)
        messages.success(request, "Logged out successfully!")
        return redirect('landing')
    else:
        return redirect('userplans')

# USER: Feedback (saved, then emailed to the support inbox)
@ratelimit('feedback', 5, 3600)
def feedback(request):
    if request.method == "GET":
        context = {'form': FeedbackForm()}
        if request.user.is_superuser:
            context['feedback'] = Feedback.objects.select_related('user').order_by('-created_at')
        return render(request, 'FIRE/feedback.html', context)
    form = FeedbackForm(request.POST)
    if form.data.get('website'):
        # Honeypot filled in: pretend success without saving or sending
        messages.success(request, "Thanks! Your feedback has been sent.")
        return redirect('feedback')
    if not form.is_valid():
        messages.warning(request, "Please choose a category and enter your feedback before submitting.")
        return render(request, 'FIRE/feedback.html', {'form': form})
    newfeedback = form.save(commit=False)
    if request.user.is_authenticated:
        newfeedback.user = request.user
    newfeedback.status = 'New'
    newfeedback.save()
    reply_to = form.cleaned_data.get('reply_email') or (request.user.email if request.user.is_authenticated else '')
    emails.feedback_notification(newfeedback, reply_to)
    messages.success(request, "Thanks! Your feedback has been sent.")
    return redirect('feedback')

def _summarize(plan):
    try:
        fi = PlanObject(plan).run()
    except Exception as e:
        print(f"summary failed for {plan.pk}: {e}")
        return None
    return fi

PLAN_SORTS = {
    'name': lambda p: p.plan_name.lower(),
    'created': lambda p: p.created_at,
    'retirement': lambda p: p.retirement_age,
    'fi_age': lambda p: (not isinstance(p.fi_age, int), p.fi_age if isinstance(p.fi_age, int) else 0),
    'funded': lambda p: -1 if p.funded_percent is None else p.funded_percent,
}

PREMIUM_FEATURES = [
    ('Tax and account analysis', 'See an itemized tax receipt for every year and how each account balance changes over time.'),
    ('Plan comparison', 'Compare up to three life plans side by side with a table and an overlay chart.'),
    ('Returns & volatility by account', 'Set the average return and how much each account swings from year to year instead of using the defaults.'),
    ('CSV & PDF downloads', 'Export the full year-by-year projection to a spreadsheet, or download a polished PDF report of your plan to save or share.'),
    ('Coast FI calculator', 'Enter a target retirement age to see how far you are from Coast FI and the amount you need to get there.'),
    ('Scenario Planning', 'Keep one main plan and explore up to 49 independent alternate scenarios.'),
]

@require_safe
def community_forum(request):
    return render(request, 'FIRE/community/forum.html')


def _save_community_profile(request, form):
    if not form.is_valid():
        return False
    form.save(commit=False).save(update_fields=form.Meta.fields)
    messages.success(request, "Your community profile was updated.")
    return True


PRIVACY_SHARES = ['share_bio', 'share_achievement_badges', 'share_posts', 'share_comments', 'share_net_worth', 'share_fi_age']


def _save_profile_privacy(request, profile):
    profile.profile_visible = request.POST.get('profile_visible') == 'on'
    for field in PRIVACY_SHARES:
        setattr(profile, field, profile.profile_visible and request.POST.get(field) == 'on')
    profile.save(update_fields=['profile_visible', *PRIVACY_SHARES])
    messages.success(request, "Your privacy settings were updated.")


@never_cache
@login_required(login_url='loginuser')
@require_http_methods(['GET', 'HEAD', 'POST'])
def community_profile(request, profile_id=None):
    owner_context = {}
    if profile_id is None:
        profile, _ = Profile.objects.get_or_create(user=request.user)
        form = CommunityProfileForm(instance=profile)
        if request.method == 'POST':
            action = request.POST.get('action')
            if action == 'privacy':
                _save_profile_privacy(request, profile)
                return redirect('community_profile')
            if action != 'community_profile':
                return HttpResponseBadRequest('Unknown profile action.')
            form = CommunityProfileForm(request.POST, instance=profile)
            if _save_community_profile(request, form):
                return redirect('community_profile')
            profile.refresh_from_db()
        owner_context = {'profile': profile, 'community_form': form}
    else:
        if request.method == 'POST':
            return HttpResponseNotAllowed(['GET', 'HEAD'])
        profile = get_object_or_404(Profile, pk=profile_id, profile_visible=True, user__is_active=True)
    from lab.views import profile_stats
    return render(request, 'FIRE/community/profile.html', {
        **owner_context,
        'display_name': profile.display_name or 'Community member',
        'bio': profile.bio if profile.share_bio else '',
        'link': profile.link if profile.share_bio else '',
        'shown': {'achievements': profile.share_achievement_badges, 'posts': profile.share_posts,
                  'comments': profile.share_comments},
        'stats': profile_stats(profile.user, net_worth=profile.share_net_worth, fi_age=profile.share_fi_age,
                               achievements=profile.share_achievement_badges),
        'avatar': profile.avatar,
        'avatar_label': profile.get_avatar_display(),
        'is_self_profile': profile_id is None,
        'member_link': reverse('community_member_profile', args=[profile.pk]) if profile.profile_visible else '',
        # A profile preview should not display the viewer's email-confirmation banner.
        'email_unverified': False,
        'ga_measurement_id': '',
    })


# USER: My Account
@never_cache
@login_required(login_url='loginuser')
def myaccount(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    community_form = CommunityProfileForm(instance=profile)
    errors = {}
    error_panel = ''
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'profile':
            error_panel = 'info'
            email = (request.POST.get('email') or '').strip()
            first_name = (request.POST.get('first_name') or '').strip()[:150]
            try:
                validate_email(email)
            except ValidationError:
                errors['email'] = 'Enter a valid email address.'
            else:
                if User.objects.filter(email__iexact=email).exclude(pk=request.user.pk).exists():
                    errors['email'] = 'That email is already associated with another account.'
            if not errors:
                email_changed = email.lower() != request.user.email.lower()
                request.user.email = email
                request.user.first_name = first_name
                request.user.save(update_fields=['email', 'first_name'])
                if email_changed:
                    profile.email_verified = False
                    profile.save(update_fields=['email_verified'])
                    auth_flows.send_verification_email(request.user)
                    messages.success(request, "Your details were updated. We sent a confirmation link to your new email.")
                else:
                    messages.success(request, "Your details were updated.")
                return redirect('myaccount')
        elif action == 'community_profile':
            error_panel = 'community'
            community_form = CommunityProfileForm(request.POST, instance=profile)
            if _save_community_profile(request, community_form):
                return redirect(reverse('myaccount') + '#community')
        elif action == 'privacy':
            _save_profile_privacy(request, profile)
            return redirect(reverse('myaccount') + '#privacy')
        elif action == 'upgrade':
            if settings.STRIPE_ENABLED or not settings.PREMIUM_DEMO_UPGRADE:
                messages.error(request, "Online upgrades are not available yet.")
            elif not profile.email_verified:
                messages.warning(request, "Please confirm your email address before upgrading.")
            elif not profile.is_premium:
                profile.is_premium = True
                profile.premium_since = timezone.now()
                profile.save(update_fields=['is_premium', 'premium_since'])
                messages.success(request, "Welcome to Premium! All premium features are now unlocked.")
            return redirect(reverse('myaccount') + '#premium')
        elif action == 'downgrade':
            if settings.STRIPE_ENABLED:
                messages.info(request, "Use 'Manage billing' to cancel your subscription.")
            elif profile.is_premium and not profile.stripe_subscription_id:
                profile.is_premium = False
                profile.premium_since = None
                profile.save(update_fields=['is_premium', 'premium_since'])
                messages.success(request, "Your account is back on the Free plan. Your saved plans are untouched.")
            elif profile.stripe_subscription_id:
                messages.error(request, "Billing is unavailable. Your Stripe subscription has not been changed.")
            return redirect(reverse('myaccount') + '#premium')
        elif action == 'disconnect':
            pk = request.POST.get('connection_id', '')
            if not pk.isascii() or not pk.isdecimal() or len(pk) > 18:
                raise Http404
            connection = get_object_or_404(PlaidConnection, owner=request.user, pk=int(pk))
            if request.POST.get('confirm') != 'yes':
                messages.error(request, "Confirm that you want to disconnect this institution.")
            else:
                try:
                    connections.disconnect(connection)
                except connections.ConnectionError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, "Institution disconnected. Your saved plan amounts were retained.")
            return redirect(reverse('myaccount') + '#connected')
        elif action == 'delete':
            error_panel = 'delete'
            if request.user.has_usable_password():
                confirmed = request.user.check_password(request.POST.get('password', ''))
            else:
                confirmation = request.POST.get('password', '').strip().lower()
                confirmed = bool(confirmation) and confirmation == request.user.email.lower()
            if confirmed:
                user = request.user
                try:
                    for connection in PlaidConnection.objects.filter(owner=user):
                        connections.disconnect(connection)
                except ConnectionError:
                    errors['delete'] = "We couldn't disconnect all linked institutions. Your account was not deleted; please retry."
                    confirmed = False
            if confirmed:
                try:
                    billing.cancel_subscriptions(profile)
                except Exception:
                    logger.exception("Could not cancel Stripe subscription during account deletion")
                    errors['delete'] = "We couldn't cancel your subscription, so your account was not deleted. Please try again or contact us."
                    confirmed = False
            if confirmed:
                logout(request)
                user.delete()
                messages.success(request, "Your account and plans were deleted.")
                return redirect('landing')
            errors.setdefault('delete', 'Incorrect confirmation. Your account was not deleted.')

    plan_count, plan_limit = _life_plan_usage(request.user)
    use_connections = connections.enabled(request.user)
    return render(request, 'FIRE/account/myaccount.html', {
        'connected_pilot': use_connections,
        'revocable_connections': [] if use_connections else PlaidConnection.objects.filter(
            owner=request.user).only('pk', 'institution_name', 'label').order_by('pk'),
        'ga_measurement_id': '',
        'profile': profile,
        'community_form': community_form,
        'error_panel': error_panel,
        'errors': errors,
        'plan_count': plan_count,
        'plan_limit': plan_limit,
        'premium_features': PREMIUM_FEATURES,
        'can_upgrade': settings.PREMIUM_DEMO_UPGRADE,
        'stripe_enabled': settings.STRIPE_ENABLED,
        'billing_intervals': billing.available_intervals() if settings.STRIPE_ENABLED else [],
        'has_customer': bool(profile.stripe_customer_id),
    })


@login_required
@require_POST
def start_checkout(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    tier = request.POST.get('tier', 'premium')
    interval = request.POST.get('interval', 'month')
    if not settings.STRIPE_ENABLED:
        messages.error(request, "Online payments are not available yet.")
    elif not profile.email_verified:
        messages.warning(request, "Please confirm your email address before upgrading.")
    elif interval not in billing.available_intervals(tier):
        messages.error(request, "That membership or billing interval is not available.")
    elif profile.membership_tier == tier:
        messages.info(request, "You already have that membership.")
    else:
        try:
            url = billing.create_checkout_url(profile, interval, tier)
        except Exception:
            logger.exception("Stripe checkout failed")
            url = None
        if url:
            return redirect(url)
        messages.error(request, "We couldn't start checkout. Please try again shortly.")
    return redirect('myaccount')


@login_required
@require_POST
def billing_portal(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if settings.STRIPE_ENABLED and profile.stripe_customer_id:
        try:
            return redirect(billing.create_portal_url(profile))
        except Exception:
            logger.exception("Stripe portal failed")
    messages.error(request, "We couldn't open billing right now. Please try again shortly.")
    return redirect('myaccount')


@csrf_exempt
@require_POST
def stripe_webhook(request):
    import stripe
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body, request.META.get('HTTP_STRIPE_SIGNATURE', ''), settings.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.error.SignatureVerificationError):
        return HttpResponse(status=400)
    try:
        billing.handle_event(event)
    except Exception:
        logger.exception("Stripe webhook handling failed")
        return HttpResponse(status=500)
    return HttpResponse(status=200)

# USER: Plans
def userplans(request):
    if settings.LAB_ENABLED:
        from lab.views import mine
        return mine(request)
    return legacy_plans(request)


def legacy_plans(request):
    if request.user.is_authenticated:
        query = request.GET.get('q', '').strip()
        sort = request.GET.get('sort', 'created')
        if sort not in PLAN_SORTS:
            sort = 'created'
        descending = request.GET.get('dir', 'desc' if sort == 'created' else 'asc') == 'desc'

        queryset = Plan.objects.filter(user=request.user)
        if query:
            queryset = queryset.filter(plan_name__icontains=query)
        plans = list(queryset)
        for plan in plans:
            fi = _summarize(plan)
            plan.fi_age = fi.fi_age if fi else "N/A"
            plan.funded_percent = fi.funded_percent if fi else None
        plans.sort(key=PLAN_SORTS[sort], reverse=descending)
        context = {
            'plans': plans, 'q': query, 'sort': sort, 'dir': 'desc' if descending else 'asc',
            'total_plans': Plan.objects.filter(user=request.user).count(),
            'sort_columns': [('name', 'Name'), ('created', 'Date Created'), ('retirement', 'Retirement Age'), ('fi_age', 'FI Age'), ('funded', 'Funded')],
        }
        return render(request, 'FIRE/userplans.html', context)
    else:
        messages.warning(request, "You must be logged in to view your plans.")
        return redirect('loginuser')

def _premium_required(request, feature):
    messages.warning(request, f"{feature} is a Premium feature. Upgrade your account to unlock it.")
    return redirect('myaccount')

# PLANS: Compare (2-3 of the user's own plans)
@login_required
def compareplans(request):
    if not user_is_premium(request.user):
        return _premium_required(request, "Plan comparison")
    ids = request.GET.getlist('plans')
    plans = list(Plan.objects.filter(user=request.user, pk__in=[i for i in ids if _is_uuid(i)]))
    if not 2 <= len(plans) <= 3:
        messages.warning(request, "Select two or three plans to compare.")
        return redirect('legacy_plans')

    rows, series = [], []
    max_age = max(plan.retirement_age for plan in plans)
    for plan in plans:
        fi = _summarize(plan)
        if fi is None:
            messages.warning(request, f"Could not generate {plan.plan_name}.")
            return redirect('legacy_plans')
        rows.append({'plan': plan, 'fi': fi})
        series.append({
            'name': plan.plan_name,
            'points': [{'x': age, 'y': nw} for age, nw in zip(fi.ages, fi.net_worths)],
            'magic': [{'x': age, 'y': m} for age, m in zip(fi.ages, fi.magic_numbers)],
        })
    return render(request, 'FIRE/compareplans.html', {'rows': rows, 'compare_data': {'series': series, 'max_age': max_age}})

def _build_fiplan(plan):
    FIplan = PlanObject(plan).run()
    FIplan.update_final_net_worth()
    return FIplan

# PLANS: Run
def runplan(request, plan_id):
    # Retrieve plan object from Django model
    plan = get_object_or_404(Plan, pk=plan_id)

    # Ensure plan belongs to requesting user
    if not _can_access_plan(request, plan):
        messages.warning(request, "You are not authorized to view that plan.")
        return redirect('legacy_plans' if request.user.is_authenticated else 'loginuser')

    error = None
    form = None
    if request.method == "POST" and not request.user.is_authenticated:
        # Editing needs an account; send visitors to sign up and keep this plan
        signup_url = reverse('signupsave', args=[plan.id])
        if request.headers.get('HX-Request'):
            response = HttpResponse(status=204)
            response['HX-Redirect'] = signup_url
            return response
        return redirect(signup_url)
    if request.method == "POST":
        form = EditPlanForm(request.POST, instance=plan)
        try:
            updatedplan = savequickedit(form, request)
            if isinstance(updatedplan, str):
                error = updatedplan
                plan.refresh_from_db()
        except Exception as e:
            print(f"Error updating: {e}")
            error = f"Error updating {plan.plan_name}."
            plan.refresh_from_db()

    FIplan = None
    try:
        FIplan = _build_fiplan(plan)
    except Exception as e:
        print(f"Error generating: {e}")
        error = error or f"Error generating {plan.plan_name}."

    if FIplan is None:
        messages.warning(request, error)
        return render(request, 'FIRE/newplan.html', {'form': PlanForm(), 'error': error})

    context = {'plan': plan, 'FIplan': FIplan, 'chart_data': FIplan.chart_data(), 'quick': quick_values(plan)}
    if error:
        context['error'] = error
    if request.method == "POST":
        context['form'] = form
        if not error:
            messages.success(request, f"{plan.plan_name} updated successfully!")
        return render(request, 'FIRE/partials/plandashboard.html', context)
    context['form'] = EditPlanForm()
    return render(request, "FIRE/runplan.html", context)

# PLANS: Create New
MAX_ANONYMOUS_PLANS = 5
MAX_USER_PLANS = 50

def _plan_limit_error(request):
    if request.user.is_authenticated:
        count = Plan.objects.filter(user=request.user).count()
        if not user_is_premium(request.user):
            if count >= settings.FREE_PLAN_LIMIT:
                return f"Free accounts can save {settings.FREE_PLAN_LIMIT} plan{'' if settings.FREE_PLAN_LIMIT == 1 else 's'}. Delete a plan or upgrade to Premium to save more."
        elif count >= MAX_USER_PLANS:
            return f"You have reached the limit of {MAX_USER_PLANS} plans. Delete one to create another."
    elif len(request.session.get('anonymous_plans', [])) >= MAX_ANONYMOUS_PLANS:
        return f"You have created {MAX_ANONYMOUS_PLANS} plans without an account. Sign up to save more."
    return None

def newplan(request):

    if request.method == "GET":
        # The Lab is the product for new work; old links land there
        return redirect('lab_home')
    limit_error = _plan_limit_error(request)
    if limit_error:
        return render(request, 'FIRE/newplan.html', {'form': PlanForm(request.POST), 'error': limit_error})
    form = PlanForm(request.POST)
    try:
        newplan = savequickplan(form, request) if 'annual_income' in request.POST else saveplan(form, request)
        if isinstance(newplan, str):
            return render(request, 'FIRE/newplan.html', {'form': form, 'error': newplan})
        if not request.user.is_authenticated:
            request.session['anonymous_plans'] = request.session.get('anonymous_plans', []) + [str(newplan.id)]
        return redirect('runplan', plan_id=newplan.id)
    except Exception as e:
        print(e)
        return render(request, 'FIRE/newplan.html', {'form': form, 'error': "Error saving plan, please try again."})

TEMPLATE_PLAN = {
    'plan_name': 'Sample plan: Start from template',
    'current_age': 30,
    'retirement_age': 55,
    'incomes': [{
        'income_category': 'Salary', 'income_name': 'Salary', 'starting_amount': 95000, 'yearly_change': 3.0,
        'bonus_rate': 0.0, 'tax_rate': 0.0, 'tax_rate_change': 0.0,
        'start_age': 'Current Age', 'stop_age': 'Target Retirement Age',
    }],
    'tax_settings': {'mode': 'auto', 'filing_status': 'single', 'state': 'NONE'},
    'expenses': [
        {'expense_category': 'Recurring', 'expense_name': 'Spending', 'starting_amount': 48000,
         'yearly_change': 2.5, 'start_age': 'Current Age', 'stop_age': 'Target Retirement Age'},
    ],
    'savings': ['Simple', {'simple_net_worth': 90000, 'simple_yearly_growth': 6.0}],
}
# PLANS: Start from a ready-made sample plan
@require_POST
def templateplan(request):
    limit_error = _plan_limit_error(request)
    if limit_error:
        messages.warning(request, limit_error)
        return redirect('legacy_plans' if request.user.is_authenticated else 'newplan')
    plan = Plan.objects.create(
        user=request.user if request.user.is_authenticated else None,
        **copy.deepcopy(TEMPLATE_PLAN))
    if not request.user.is_authenticated:
        request.session['anonymous_plans'] = request.session.get('anonymous_plans', []) + [str(plan.id)]
    return redirect('runplan', plan_id=plan.id)

# PLANS: Withdrawal-phase projection (Premium, never saved)
def withdrawal(request, plan_id):
    plan = get_object_or_404(Plan, pk=plan_id)
    if not _can_access_plan(request, plan):
        raise Http404("Plan not found.")
    if not user_is_premium(request.user):
        return JsonResponse({'error': 'Withdrawal planning is a Premium feature.'}, status=403)

    def number(name, default, low, high):
        try:
            return min(max(float(request.GET.get(name, default)), low), high)
        except (TypeError, ValueError):
            return default

    try:
        fi = PlanObject(plan).run()
        raw_return = request.GET.get('return')
        annual_return = None if raw_return in (None, '') else number('return', 0, 0, 12)
        return JsonResponse(fi.withdrawal_data(
            end_age=int(number('end_age', 95, plan.retirement_age + 1, 110)),
            inflation=number('inflation', 2.5, 0, 8),
            annual_return=annual_return,
            spending_percent=number('spending', 100, 25, 200),
        ))
    except Exception as e:
        print(f"withdrawal failed for {plan.pk}: {e}")
        return JsonResponse({'error': 'Could not calculate retirement spending.'}, status=400)

# PLANS: What-if projection (never saved)
def whatif(request, plan_id):
    plan = get_object_or_404(Plan, pk=plan_id)
    if not _can_access_plan(request, plan):
        raise Http404("Plan not found.")
    if not user_is_premium(request.user):
        return JsonResponse({'error': 'What-if scenarios are a Premium feature.'}, status=403)

    def number(name, default, low, high):
        try:
            return min(max(float(request.GET.get(name, default)), low), high)
        except (TypeError, ValueError):
            return default

    scenario = copy.copy(plan)
    scenario.retirement_age = int(number('retirement_age', plan.retirement_age, plan.current_age + 1, 101))
    try:
        fi = PlanObject(
            scenario,
            return_delta=number('return_delta', 0, -10, 10),
            extra_savings=number('extra_savings', 0, -1_000_000, 1_000_000),
        ).run()
    except Exception as e:
        print(f"what-if failed for {plan.pk}: {e}")
        return JsonResponse({'error': 'Could not calculate this scenario.'}, status=400)
    return JsonResponse(fi.whatif_data())

def _owned_plan(request, plan_id):
    plan = get_object_or_404(Plan, pk=plan_id)
    if plan.user != request.user:
        raise Http404("Plan not found.")
    return plan

# PLANS: Rename
@login_required
@require_POST
def renameplan(request, plan_id):
    plan = _owned_plan(request, plan_id)
    name = request.POST.get('plan_name', '').strip()[:50]
    if not name:
        messages.warning(request, "Plan name cannot be empty.")
    else:
        plan.plan_name = name
        plan.save(update_fields=['plan_name'])
        messages.success(request, f"Plan renamed to {name}.")
    return redirect('legacy_plans')

# PLANS: Delete        
@login_required
@require_POST
def deleteplan(request, plan_id):
    plan = _owned_plan(request, plan_id)
    name = plan.plan_name
    try:
        plan.delete()
        messages.success(request, f"{name} deleted successfully!")
    except Exception as e:
        messages.warning(request, f"Error deleting {name}.")
    return redirect('legacy_plans')
    
# PLANS: Copy
@login_required
def copyplan(request, plan_id):
    plan = _owned_plan(request, plan_id)
    plan_name = plan.plan_name
    limit_error = _plan_limit_error(request)
    if limit_error:
        messages.warning(request, limit_error)
        return redirect('legacy_plans')
    try:
        plan.pk = None
        plan.id = uuid.uuid4()
        plan._state.adding = True
        plan.plan_name = f"{plan_name} (copy)"[:50]
        plan.save()
        messages.success(request, f"{plan_name} copied successfully!")
    except Exception as e:
        print(f"copyplan: {e}")
        messages.warning(request, f"Error copying {plan_name}.")
    return redirect('legacy_plans')


# PLANS: Download PDF (Premium)
def downloadpdf(request, plan_id):
    plan = get_object_or_404(Plan, id=plan_id)
    if not _can_access_plan(request, plan):
        raise Http404("Plan not found.")
    if not user_is_premium(request.user):
        return _premium_required(request, "PDF report")
    try:
        FIplan = _build_fiplan(plan)
        pdf = pdf_report.build_plan_pdf(plan, FIplan, FIplan.chart_data())
    except Exception:
        logging.getLogger(__name__).exception("PDF generation failed")
        messages.warning(request, f"Could not create the PDF for {plan.plan_name}.")
        return redirect('runplan', plan_id=plan.id)
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="plan_{plan_id}.pdf"'
    return response


# PLANS: Download
def downloadplan(request, plan_id):
    # Retrieve plan object from Django model
    plan = get_object_or_404(Plan, id=plan_id)
    if not _can_access_plan(request, plan):
        raise Http404("Plan not found.")
    if not user_is_premium(request.user):
        return _premium_required(request, "CSV download")

    try:
        FIplan = _build_fiplan(plan)

        # Set up response object for return of csv file
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="plan_{plan_id}.csv"'

        # Set up writer object to store plan data
        writer = csv.writer(response)

        # Create header row based on plan entires
        header_row = ['Age', 'Year']

        for income in FIplan.incomes:
            if income['income_category'] == "Salary":
                header_row.extend([income['income_name'] + ': Gross', income['income_name'] + ': Bonus', income['income_name'] + ': Tax', income['income_name'] + ': Net'])
            else:
                header_row.extend([income['income_name'] + ': Gross', income['income_name'] + ': Tax', income['income_name'] + ': Net'])
        
        for expense in FIplan.expenses:
            header_row.extend([expense['expense_name']])
        
        header_row.extend(['Savings'])
        
        for account in FIplan.accounts[1:]:
            category = account.get('saving_category')
            name = account.get('saving_name', 'Investments')
            if category == "ESRP":
                header_row.extend([name + ": Start", name + ": Cont. Limit", name + ": Cont. Amount", name + ": Employer Cont. Amount", name + ": End"])
            elif category in ("HSA", "IRA"):
                header_row.extend([name + ": Start", name + ": Cont. Limit", name + ": Cont. Amount", name + ": End"])
            else:
                header_row.extend([name + ": Start", name + ": Cont. Amount", name + ": End"])
        
        header_row.extend(['Net Worth', 'Magic Number', 'Withdraw Rate'])
        
        # Write header row
        writer.writerow(header_row)

        # Write data rows
        for row in FIplan.plan_data:
            writer.writerow(row)

        # Return csv response
        return response
    except Exception as e:
        print(f"downloadplan: {e}")
        messages.warning(request, f"Error downloading {plan.plan_name}.")
        return redirect('legacy_plans')
    

# HTMX: Add Section
def create_incomes_section(request):
    return render(request, 'FIRE/partials/section_incomes.html')

# HTMX: Add Section
def create_expenses_section(request):
    return render(request, 'FIRE/partials/section_expenses.html')

# HTMX: Add Section
def create_savings_section(request):
    return render(request, 'FIRE/partials/section_savings.html')

# HTMX: Add New Entry
def create_income(request):
    entry_count = int(request.GET.get("entry_count"))+1
    return render(request, 'FIRE/partials/new_income.html', {'entry_count': entry_count})

# HTMX: Add New Entry
def create_expense(request):
    entry_count = int(request.GET.get("entry_count"))+1
    return render(request, 'FIRE/partials/new_expense.html', {'entry_count': entry_count})

#HTMX: Savings Method
def savings_method(request):
    if request.GET.get('saving_option') == 'Simple':
        return render(request, 'FIRE/partials/savings_method_simple.html')
    elif request.GET.get('saving_option') == 'Recommended':
        return render(request, 'FIRE/partials/savings_method_recommended.html')
    elif request.GET.get('saving_option') == 'Custom':
        if not user_is_premium(request.user):
            return render(request, 'FIRE/partials/savings_method_locked.html')
        return render(request, 'FIRE/partials/savings_method_custom.html')
    else:
        return render(request, 'FIRE/partials/none.html')

# HTMX: Add New Entry
def create_saving(request):
    entry_count = int(request.GET.get("entry_count"))
    esrp_count = int(request.GET.get("esrp_count"))
    hsa_count = int(request.GET.get("hsa_count"))
    ira_count = int(request.GET.get("ira_count"))
    tba_count = int(request.GET.get("tba_count"))
    custom = request.GET.get("custom") == "1"
    if entry_count < (MAX_CUSTOM_ACCOUNTS if custom else 4):
        return render(request, 'FIRE/partials/new_saving.html', {'custom': custom, 'entry_count': entry_count, 'esrp_count': esrp_count, 'hsa_count': hsa_count, 'ira_count': ira_count, 'tba_count': tba_count})
    else:
        return render(request, 'FIRE/partials/none.html')

# HTMX: Add Category Fields
def income_fields(request):
    category = request.GET.get("income_category")
    salary_count = request.GET.get("salary_count")
    recurring_income_count = request.GET.get("recurring_income_count")
    one_time_income_count = request.GET.get("one_time_income_count")
    ages = [num for num in range(int(request.GET.get("min_age")),int(request.GET.get("max_age")))]
    if category == "Salary":
        ages[0] = "Current Age"
        ages[-1] = "Target Retirement Age"
        return render(request, 'FIRE/partials/fields_income_salary.html', {'ages' : ages, 'salary_count' : salary_count})
    elif category == "Recurring":
        ages[0] = "Current Age"
        ages[-1] = "Target Retirement Age"
        return render(request, 'FIRE/partials/fields_income_recurring.html', {'ages' : ages, 'recurring_income_count' : recurring_income_count})
    elif category == "One-time":
        return render(request, 'FIRE/partials/fields_income_one_time.html', {'ages' : ages, 'one_time_income_count' : one_time_income_count})
    else:
        return render(request, 'FIRE/partials/fields_income_none.html')

# HTMX: Add Category Fields    
def expense_fields(request):
    category = request.GET.get("expense_category")
    recurring_expense_count = request.GET.get("recurring_expense_count")
    one_time_expense_count = request.GET.get("one_time_expense_count")
    ages = [num for num in range(int(request.GET.get("min_age")),int(request.GET.get("max_age")))]
    if category == "Recurring":
        ages[0] = "Current Age"
        ages[-1] = "Target Retirement Age"
        return render(request, 'FIRE/partials/fields_expenses_recurring.html', {'ages' : ages, 'recurring_expense_count' : recurring_expense_count})
    elif category == "One-time":
        return render(request, 'FIRE/partials/fields_expenses_one_time.html', {'ages' : ages, 'one_time_expense_count' : one_time_expense_count})
    else:
        return render(request, 'FIRE/partials/fields_expenses_none.html')

# HTMX: Add Category Fields
def saving_fields(request):
    category = request.GET.get("saving_category")
    custom = request.GET.get("custom") == "1"
    ages = [num for num in range(int(request.GET.get("min_age")),int(request.GET.get("max_age")))]
    templates = {
        'ESRP': 'FIRE/partials/fields_savings_esrp.html',
        'HSA': 'FIRE/partials/fields_savings_hsa.html',
        'IRA': 'FIRE/partials/fields_savings_ira.html',
        'TBA': 'FIRE/partials/fields_savings_tba.html',
        'HYSA': 'FIRE/partials/fields_savings_hysa.html',
    }
    if category not in templates:
        return render(request, 'FIRE/partials/fields_savings_none.html')
    # Only Custom plans may hold several accounts of one type
    if not custom and int(request.GET.get(f"{category.lower()}_count", 0)) != 0:
        return render(request, 'FIRE/partials/fields_savings_none.html')
    return render(request, templates[category], {'ages': ages, 'custom': custom})
# HTMX: Add Entry Table    
def income_table(request):
    if request.GET.get('income_category') == "None":
        return render(request, 'FIRE/partials/table_none.html')
    
    try:
        min_age = int(request.GET.get("min_age"))
        max_age = int(request.GET.get("max_age"))
        ages = [age for age in range(min_age,max_age)]

        if request.GET.get('income_category') == "One-time":
            amount = int(request.GET.get("amount"))
            lump_sum_age = int(request.GET.get("age"))
            tax_rate = float(request.GET.get("tax_rate"))

            data = []
            year_dict = {}
            year_dict['age'] = lump_sum_age
            year_dict['gross_amount'] = '${:,}'.format(amount)
            year_dict['tax_amount'] = '${:,}'.format(math.floor(amount * round(tax_rate/100,3)))
            year_dict['net_amount'] = '${:,}'.format(amount - math.floor(amount * round(tax_rate/100,3)))
            data.append(year_dict)
            return render(request, 'FIRE/partials/table_income_one_time.html', {'data': data})
        
        else:
            starting_amount = int(request.GET.get("starting_amount"))
            yearly_change = float(request.GET.get("yearly_change"))
            tax_rate = float(request.GET.get("tax_rate"))
            tax_rate_change = float(request.GET.get("tax_rate_change"))
            start_age = request.GET.get("start_age")
            if start_age == "Current Age":
                start_age = min_age
            else:
                start_age = int(start_age)
            stop_age = request.GET.get("stop_age")
            if stop_age == "Target Retirement Age":
                stop_age = max_age-1
            else:
                stop_age = int(stop_age)
            income_age_range = [age for age in range(start_age,stop_age+1)]
            gross_amounts = [math.floor(starting_amount * ((1 + round(yearly_change/100,3)) ** year)) for year in range(0,len(income_age_range))]
            gross_amounts_dict = dict(zip(income_age_range, gross_amounts))
            gross_amounts = [gross_amounts_dict[age] if age in gross_amounts_dict else 0 for age in ages]
            tax_rates = [round(((tax_rate) + (year * tax_rate_change)),3) for year in range(0,len(income_age_range))]
            tax_rates_dict = dict(zip(income_age_range,tax_rates))
            tax_rates = [tax_rates_dict[age] if age in tax_rates_dict else 0 for age in ages]

            if request.GET.get('income_category') == "Salary":
                bonus_rate = float(request.GET.get("bonus_rate"))
                bonus_amounts = [math.floor(gross_amounts[year] * round(bonus_rate/100,3)) for year in range(0,len(ages))]
                tax_amounts = [math.floor((gross_amounts[year] + bonus_amounts[year]) * round(tax_rates[year]/100,3)) for year in range(0,len(ages))]
                net_amounts = [math.floor(gross_amounts[year] + bonus_amounts[year] - tax_amounts[year]) for year in range(0,len(ages))]
                
                data = []
                for age in range(0,len(ages)):
                    year_dict = {}
                    year_dict['age'] = ages[age]
                    year_dict['gross_amount'] = '${:,}'.format(gross_amounts[age])
                    year_dict['bonus_amount'] = '${:,}'.format(bonus_amounts[age])
                    year_dict['tax_amount'] = '${:,}'.format(tax_amounts[age])
                    year_dict['net_amount'] = '${:,}'.format(net_amounts[age])
                    data.append(year_dict)
                return render(request, 'FIRE/partials/table_income_salary.html', {'data': data})
            
            else: 
                tax_amounts = [math.floor((gross_amounts[year]) * round(tax_rates[year]/100,3)) for year in range(0,len(ages))]
                net_amounts = [math.floor(gross_amounts[year] - tax_amounts[year]) for year in range(0,len(ages))]
                
                data = []
                for age in range(0,len(ages)):
                    year_dict = {}
                    year_dict['age'] = ages[age]
                    year_dict['gross_amount'] = '${:,}'.format(gross_amounts[age])
                    year_dict['tax_amount'] = '${:,}'.format(tax_amounts[age])
                    year_dict['net_amount'] = '${:,}'.format(net_amounts[age])
                    data.append(year_dict)
                return render(request, 'FIRE/partials/table_income_recurring.html', {'data': data})
    except Exception as e:
        print(f"Income Table: {e}")
        return render(request, 'FIRE/partials/table_none.html')

# HTMX: Add Entry Table 
def expense_table(request):
    if request.GET.get('expense_category') == "None":
        return render(request, 'FIRE/partials/table_none.html')
    min_age = int(request.GET.get("min_age"))
    max_age = int(request.GET.get("max_age"))
    ages = [age for age in range(min_age,max_age)]

    if request.GET.get('expense_category') == "One-time":
        amount = int(request.GET.get("amount"))
        lump_sum_age = int(request.GET.get("age"))

        data = []
        year_dict = {}
        year_dict['age'] = lump_sum_age
        year_dict['amount'] = '${:,}'.format(amount)
        data.append(year_dict)
        return render(request, 'FIRE/partials/table_expense_one_time.html', {'data': data})
    
    else:
        starting_amount = int(request.GET.get("starting_amount"))
        yearly_change = float(request.GET.get("yearly_change"))
        start_age = request.GET.get("start_age")
        if start_age == "Current Age":
            start_age = min_age
        else:
            start_age = int(start_age)
        stop_age = request.GET.get("stop_age")
        if stop_age == "Target Retirement Age":
            stop_age = max_age-1
        else:
            stop_age = int(stop_age)

        expense_age_range = [age for age in range(start_age,stop_age+1)]
        amounts = [math.floor(starting_amount * ((1 + round(yearly_change/100,3)) ** year)) for year in range(0,len(expense_age_range))]
        amounts_dict = dict(zip(expense_age_range, amounts))
        amounts = [amounts_dict[age] if age in amounts_dict else 0 for age in ages]
            
        data = []
        for age in range(0,len(ages)):
            year_dict = {}
            year_dict['age'] = ages[age]
            year_dict['amount'] = '${:,}'.format(amounts[age])
            data.append(year_dict)
        return render(request, 'FIRE/partials/table_expense_recurring.html', {'data': data})


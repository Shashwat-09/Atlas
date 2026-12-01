"""Indian names: what speech to text should listen for, and fixing the ones it misheard.

hint_words() gives the words worth telling the recogniser about (the user's own first).
correct() fixes a misheard singer, song or taught name by how it sounds, with Indian English in mind
(v/w, sh/s, z/j, th/t, aa/a, oo/u, ee/i, doubled letters, a silent h), and only where a name is
expected: after "play", "search", "song", "by", "call" and the like. Ordinary English words are
never rewritten.

The user teaches names with "my name is ...", "remember the name ..." or "it's spelled V-A-R-O-O-N";
they are kept in the setting "voice.names".
"""

from __future__ import annotations

import functools
import logging
import re
from typing import Any

from . import db
from .bus import bus
from .tools.registry import ToolError, tool

log = logging.getLogger("buddy.names")

MAX_NAMES = 200
MAX_TEXT = 300  # a longer text is left as it is


MAX_WORD = 40  # letters of a word that are compared: no name is longer


def _split(text: str) -> list[str]:
    return [x.strip() for x in text.replace("\n", " ").split(",") if x.strip()]


# ---------------------------------------------------------------- built-in names (plain facts)
ARTISTS = _split("""
Arijit Singh, Diljit Dosanjh, Shreya Ghoshal, A. R. Rahman, Pritam, Badshah, Honey Singh, Neha Kakkar, Atif Aslam,
Sonu Nigam, Kumar Sanu, Udit Narayan, Alka Yagnik, Lata Mangeshkar, Asha Bhosle, Kishore Kumar, Mohammed Rafi, Mukesh,
Jubin Nautiyal, Darshan Raval, Armaan Malik, Amit Trivedi, Vishal Mishra, B Praak, Jasleen Royal, Guru Randhawa,
Sidhu Moose Wala, AP Dhillon, Karan Aujla, Shubh, Ammy Virk, Jass Manak, Harrdy Sandhu, Hardy Sandhu, Satinder Sartaaj,
Gurdas Maan, Mika Singh, Daler Mehndi, Sukhwinder Singh, Kailash Kher, Rahat Fateh Ali Khan, Nusrat Fateh Ali Khan,
Jagjit Singh, Ghulam Ali, Pankaj Udhas, Hariharan, Shankar Mahadevan, Vishal Shekhar, Shekhar Ravjiani,
Vishal Dadlani, Sunidhi Chauhan, Monali Thakur, Neeti Mohan, Tulsi Kumar, Palak Muchhal, Dhvani Bhanushali,
Asees Kaur, Jonita Gandhi, Shilpa Rao, Rekha Bhardwaj, Harshdeep Kaur, Kanika Kapoor, Shalmali Kholgade, Benny Dayal,
Mohit Chauhan, Ankit Tiwari, Papon, Javed Ali, Mithoon, Sachin Jigar, Tanishk Bagchi, Himesh Reshammiya, Anu Malik,
Anirudh Ravichander, Sid Sriram, Yuvan Shankar Raja, Ilaiyaraaja, Devi Sri Prasad, Thaman, Chinmayi, Haricharan,
Anuv Jain, Prateek Kuhad, Aditya Rikhari, Seedhe Maut, Divine, Raftaar, Emiway Bantai, KR$NA, Ritviz, Nucleya,
Aditya Gadhvi, Kinjal Dave, Geeta Rabari, Falguni Pathak, Osman Mir, Aishwarya Majmudar, Jigardan Gadhavi,
Hansraj Raghuwanshi, Anuradha Paudwal, Gulshan Kumar, Sachet Tandon, Parampara Tandon, Stebin Ben, Rochak Kohli,
Payal Dev, Afsana Khan, Nooran Sisters, Master Saleem, Labh Janjua, Babbu Maan, Nimrat Khaira, Sunanda Sharma,
Maninder Buttar, Jaani, Arjan Dhillon, Prabh Deep, Talwiinder, Faheem Abdullah, King, Kaifi Khalil, Ali Sethi,
Coke Studio, Salim Sulaiman, Shankar Ehsaan Loy, Ajay Atul, Vijay Yesudas, Yesudas, Balasubrahmanyam, Chithra,
Taylor Swift, Ed Sheeran, Coldplay, The Weeknd, Justin Bieber, Dua Lipa, Imagine Dragons, Maroon 5, Alan Walker
""")

ACTORS = _split("""
Shah Rukh Khan, Salman Khan, Aamir Khan, Amitabh Bachchan, Akshay Kumar, Hrithik Roshan, Ranbir Kapoor, Ranveer Singh,
Deepika Padukone, Alia Bhatt, Katrina Kaif, Kareena Kapoor, Priyanka Chopra, Anushka Sharma, Shraddha Kapoor,
Kiara Advani, Kriti Sanon, Rashmika Mandanna, Janhvi Kapoor, Sara Ali Khan, Ananya Panday, Vicky Kaushal,
Kartik Aaryan, Ayushmann Khurrana, Rajkummar Rao, Pankaj Tripathi, Nawazuddin Siddiqui, Manoj Bajpayee, Irrfan Khan,
Sushant Singh Rajput, Tiger Shroff, Varun Dhawan, Sidharth Malhotra, Shahid Kapoor, Saif Ali Khan, Ajay Devgn, Kajol,
Madhuri Dixit, Sridevi, Aishwarya Rai, Rajinikanth, Kamal Haasan, Prabhas, Allu Arjun, Ram Charan, Mahesh Babu,
Vijay Sethupathi, Dhanush, Suriya, Yash, Nayanthara, Samantha Ruth Prabhu, Tamannaah Bhatia, Triptii Dimri,
Paresh Rawal, Boman Irani, Anil Kapoor, Jackie Shroff, Sanjay Dutt, Govinda, Virat Kohli, Rohit Sharma, MS Dhoni,
Sachin Tendulkar, Jasprit Bumrah, Rishabh Pant, Hardik Pandya, Ravindra Jadeja, Shubman Gill, KL Rahul,
Neeraj Chopra, Narendra Modi, Rahul Gandhi, Kapil Sharma, Zakir Khan, Samay Raina, Carry Minati, Bhuvan Bam,
Dhruv Rathee, Ranveer Allahbadia, Tanmay Bhat
""")

SONGS = _split("""
Kesariya, Kabira, Kabira Encore, Tum Hi Ho, Channa Mereya, Ae Dil Hai Mushkil, Raabta, Ilahi, Badtameez Dil, Balam Pichkari,
Kun Faya Kun, Tum Se Hi, Tujh Mein Rab Dikhta Hai, Chaiyya Chaiyya, Jai Ho, Dil Se Re, Kal Ho Naa Ho, Pehla Nasha,
Tere Bina, Tera Ban Jaunga, Bekhayali, Apna Bana Le, Chaleya, Jhoome Jo Pathaan, Besharam Rang, Heeriye, Satranga,
Pehle Bhi Main, Arjan Vailly, Phir Aur Kya Chahiye, Tere Vaaste, O Maahi, Lutt Putt Gaya, Not Ramaiya Vastavaiya,
Raatan Lambiyan, Ranjha, Shiddat, Srivalli, Oo Antava, Naatu Naatu, Excuses, Brown Munde, Insane, Softly,
Pasoori, Agar Tum Saath Ho, Matargashti, Safarnama, Hawayein, Janam Janam, Gerua, Zaalima, Nashe Si Chadh Gayi,
Ghungroo, Kar Gayi Chull, Kala Chashma, Abhi Toh Party Shuru Hui Hai, London Thumakda, Gallan Goodiyaan, Nagada Sang Dhol,
Deewani Mastani, Malhari, Ghoomar, Binte Dil, Khalibali, Ik Vaari Aa, Phir Le Aya Dil, Khairiyat, Shayad, Tera Yaar Hoon Main,
Dil Diyan Gallan, Swag Se Swagat, Mere Sohneya, Tujhe Kitna Chahne Lage, Mann Mera, Maahi Ve, Teri Meri, Tere Mast Mast Do Nain,
Munni Badnaam, Sheila Ki Jawani, Chikni Chameli, Kajra Re, Lungi Dance, Subhanallah, Iktara, Sadda Haq, Nadaan Parindey,
Phir Se Ud Chala, Rockstar, Mast Magan, Samjhawan, Sun Saathiya, Humsafar, Bolna, Roke Na Ruke Naina, Ve Maahi, Mera Yaar,
Lover, Born To Shine, GOAT, Do You Know, Proper Patola, 5 Taara, Patiala Peg, Laembadgini, Raat Di Gedi, Vibe, Hass Hass, Husn,
Ishq, Mi Amor, Wavy, Cheques, We Rollin, Elevated, Tauba Tauba, Winning Speech, Softly, Admirin You, On Top,
Aaj Ki Raat, Illuminati, Nain Matakka, Sajni, Dekhha Tenu, Soulmate, Maan Meri Jaan, Tu Maan Meri Jaan, Kahani Suno, Baarishein,
Husn, Gul, Alag Aasmaan, Cold Mess, Kasoor, Saiyaara, Ishq Hai, Jo Tum Mere Ho, Samjho Na, Tu Hai Kahan, Iraaday, Jhol,
Hanuman Chalisa, Om Namah Shivaya, Gayatri Mantra, Achyutam Keshavam, Shiv Tandav Stotram, Deva Shree Ganesha,
Mann Mohini, Khalasi, Vhalam Aavo Ne, Chogada, Kamariya, Dholida, Odhani, Kesariyo Rang Lagyo, Sanedo,
Lag Jaa Gale, Pal Pal Dil Ke Paas, Yeh Shaam Mastani, Roop Tera Mastana, Mere Sapno Ki Rani, Kya Hua Tera Wada,
Chura Liya Hai Tumne, Dum Maro Dum, Tumse Milke Dil Ka, Tip Tip Barsa Paani, Tu Cheez Badi Hai Mast Mast, Ek Ladki Ko Dekha,
Tujhe Dekha To, Mehndi Laga Ke Rakhna, Bole Chudiyan, Suraj Hua Maddham, Kabhi Khushi Kabhie Gham, Dola Re Dola,
Barso Re, Luka Chuppi, Rang De Basanti, Maa, Aankhon Mein Teri, Dard E Disco, Aashiqui, Sanam Re, Galliyan, Banjaara,
Tum Jo Aaye, Pee Loon, O Re Piya, Teri Ore, Tere Sang Yaara, Thodi Der, Phir Bhi Tumko Chaahunga, Baarish, Main Tera Boyfriend,
Dil Chori, Coca Cola, Aankh Marey, Dilbar, Saki Saki, Mukkabla, Garmi, Nazar Lag Jayegi, Genda Phool, Jugnu, Paani Paani,
Heer, Heer Ranjha, Heer Aasmani
""")

FILMS = _split("""
Dilwale Dulhania Le Jayenge, Sholay, Lagaan, Dangal, Bajrangi Bhaijaan, Baahubali, Pushpa, Kantara, Jawan, Pathaan,
Brahmastra, Aashiqui 2, Yeh Jawaani Hai Deewani, Zindagi Na Milegi Dobara, Dil Chahta Hai, Andaz Apna Apna, Hera Pheri,
Golmaal, Munna Bhai, Taare Zameen Par, Chak De India, Kabir Singh, Shershaah, Gully Boy, Padmaavat, Bajirao Mastani,
Ramleela, Tamasha, Barfi, Drishyam, Andhadhun, Stree, Bhediya, Dhurandhar, Mirzapur, Sacred Games, Panchayat, Kota Factory,
Scam 1992, Jodhaa Akbar, Kuch Kuch Hota Hai, Mohabbatein, Veer Zaara, Saiyaara, Chhaava, Sikandar
""")

APPS = _split("""
WhatsApp, YouTube, Spotify, Chrome, Instagram, Telegram, Notepad, VS Code, Flipkart, Myntra, Swiggy, Zomato, Blinkit,
Zepto, Paytm, PhonePe, Google Pay, Hotstar, JioCinema, JioSaavn, Gaana, Wynk, MakeMyTrip, IRCTC, Ola, Rapido,
BookMyShow, Zerodha, Groww, CRED, Meesho, Nykaa, BigBasket, DigiLocker, Discord, Netflix, Prime Video, Claude, ChatGPT
""")

CITIES = _split("""
Mumbai, Delhi, Bengaluru, Hyderabad, Chennai, Kolkata, Pune, Ahmedabad, Surat, Vadodara, Rajkot, Gandhinagar, Jaipur,
Udaipur, Jodhpur, Lucknow, Kanpur, Varanasi, Prayagraj, Noida, Gurugram, Ghaziabad, Faridabad, Chandigarh, Ludhiana,
Amritsar, Dehradun, Rishikesh, Haridwar, Shimla, Manali, Srinagar, Bhopal, Indore, Ujjain, Gwalior, Nagpur, Nashik,
Aurangabad, Kolhapur, Thane, Navi Mumbai, Goa, Panaji, Mysuru, Mangaluru, Coimbatore, Madurai, Kochi,
Thiruvananthapuram, Visakhapatnam, Vijayawada, Tirupati, Bhubaneswar, Puri, Patna, Ranchi, Raipur, Guwahati, Shillong,
Siliguri, Darjeeling, Dwarka, Somnath, Anand, Bhavnagar, Jamnagar, Bhuj, Ayodhya, Mathura, Vrindavan, Agra
""")

FIRST_NAMES = _split("""
Aarav, Aditya, Akash, Akshay, Aman, Amit, Anand, Aniket, Ankit, Ankita, Anjali, Ananya, Anuj, Arjun, Aryan, Ashish, Avni,
Ayush, Bhavesh, Bhavya, Chirag, Darshan, Deepak, Dev, Dhruv, Dhvani, Divya, Diya, Gaurav, Harsh, Harshil, Hetal,
Hardik, Ishaan, Ishita, Jatin, Jay, Jignesh, Kajal, Karan, Kartik, Kavya, Ketan, Khushi, Kiran, Krish, Krishna, Krunal,
Kunal, Lakshmi, Madhav, Mahesh, Manish, Meera, Mihir, Mohit, Naman, Neha, Nidhi, Nikhil, Nisha, Nishant, Om, Parth,
Pooja, Prachi, Pranav, Pranjal, Prashant, Pratik, Priya, Priyanka, Rahul, Raj, Rajesh, Rakesh, Ramesh, Ravi, Rishabh,
Ritika, Riya, Rohan, Rohit, Sachin, Sagar, Sahil, Sakshi, Sanjana, Sanjay, Sanskriti, Sarthak, Saurabh, Shashwat,
Shivam, Shivani, Shreya, Shruti, Shubham, Siddharth, Simran, Sneha, Soham, Sonal, Suresh, Swati, Tanvi, Tarun, Tejas,
Trisha, Tushar, Urvashi, Vaibhav, Varun, Vedant, Vidhi, Vijay, Vikas, Vikram, Vinay, Viraj, Vishal, Vivek, Yash, Yuvraj,
Zoya, Aaradhya, Jhanvi, Dhairya, Devansh, Hriday, Kashvi, Lakshya, Myra, Nakul, Om Prakash, Pihu, Rudra, Samarth, Vihaan,
Aakash, Aarti, Abhay, Abhijeet, Abhinav, Abhishek, Aishwarya, Ajay, Ajit, Alok, Amar, Amitabh, Amol, Amrita, Anil,
Anirudh, Anita, Anjana, Ankur, Anmol, Ansh, Anshul, Anu, Anup, Anurag, Anushka, Aparna, Apoorva, Archana, Arnav, Arpit,
Arun, Aruna, Arvind, Ashok, Ashwin, Asha, Atharva, Atul, Avinash, Balaji, Bharat, Bharti, Bhavna, Chandan, Charu, Chetan,
Daksh, Dhanush, Deepa, Deepika, Deepti, Devendra, Devika, Dharmesh, Dinesh, Dipak, Disha, Eshan, Esha, Farhan, Fatima, Ganesh,
Garima, Gauri, Gautam, Geeta, Girish, Gopal, Govind, Harish, Harshad, Hemant, Hema, Heena, Himanshu, Hitesh, Imran, Indira,
Irfan, Isha, Ishan, Ishwar, Jagdish, Jaya, Jayesh, Jinal, Jitendra, Juhi, Jyoti, Kabir, Kalpana, Kamala, Karishma, Karthik,
Kaushik, Keshav, Kirti, Komal, Kriti, Kshitij, Kushal, Lalit, Lata, Lokesh, Madhu, Madhuri, Mahendra, Malini, Manan, Manasi,
Manisha, Manoj, Mansi, Mayank, Mayur, Meena, Meenakshi, Megha, Milan, Milind, Mitali, Mitesh, Mukesh, Murali, Namrata, Namita,
Narendra, Naresh, Natasha, Naveen, Neelam, Neeraj, Neeta, Nilesh, Nimisha, Nirav, Nitin, Nitish, Niyati, Omkar, Padma, Pallavi,
Pankaj, Paras, Parul, Parvati, Payal, Piyush, Poonam, Prabhas, Pradeep, Prakash, Pramod, Pranay, Prateek, Praveen, Preeti,
Prem, Pritam, Priti, Puja, Pulkit, Punit, Purvi, Radha, Radhika, Raghav, Raghu, Rajat, Rajendra, Rajeev, Rajiv, Rakhi, Ram,
Rama, Ranbir, Ranjit, Ranveer, Rashmi, Reena, Rekha, Renu, Reshma, Richa, Riddhi, Rishi, Ritesh, Ritu, Rohini, Roshni, Ruchi,
Rupali, Rutvik, Sameer, Samir, Samiksha, Sandeep, Sandhya, Sangeeta, Sanjeev, Santosh, Sarika, Satish, Savita, Seema, Shailesh,
Shalini, Shankar, Sharad, Shashank, Sheetal, Shikha, Shilpa, Shraddha, Shrey, Shweta, Siddhi, Smita, Smriti, Sonali, Sonam,
Sonia, Srikant, Srinivas, Subhash, Sudha, Sudhir, Sujata, Sujit, Suman, Sumit, Sunil, Sunita, Supriya, Suraj, Surbhi, Surya,
Sushant, Sushil, Sushma, Swapnil, Tanmay, Tanya, Tara, Tina, Uday, Ujjwal, Uma, Umang, Umesh, Usha, Utkarsh, Vandana, Vansh,
Varoon, Varsha, Varshil, Veena, Venkat, Vidya, Vimal, Vineet, Vinod, Vipul, Virat, Vishnu, Vivaan, Yamini, Yogesh, Zara,
Aditi, Amita, Arpita, Gita, Harshita, Kavita, Lalita, Mamta, Nikita, Nivedita, Rachna, Rita, Sapna, Sarita, Sita, Vinita
""")

LAST_NAMES = _split("""
Agarwal, Ahuja, Arora, Bansal, Bhatt, Bhattacharya, Bhagat, Chauhan, Chaudhary, Chopra, Choudhury, Dave, Desai,
Deshmukh, Dixit, Dubey, Gandhi, Garg, Ghosh, Gill, Goswami, Gupta, Iyer, Iyengar, Jadhav, Jain, Jha, Joshi, Kapoor,
Kaur, Khanna, Khatri, Kulkarni, Kumar, Malhotra, Mehta, Menon, Mishra, Modi, Mukherjee, Nair, Naidu, Pandey, Pandya,
Parekh, Parikh, Patel, Pathak, Patil, Pillai, Prajapati, Rana, Rao, Rathod, Rawat, Reddy, Saxena, Sethi, Shah, Sharma,
Shetty, Shukla, Singh, Sinha, Solanki, Srivastava, Subramanian, Thakkar, Thakur, Tiwari, Tripathi, Trivedi, Upadhyay,
Vaghela, Varma, Verma, Vyas, Yadav, Zala
""")

# English words a near match must never touch. The everyday ones that sound like a listed name come
# first; the rest are simply common. Anything here stays as it was said.
COMMON = frozenset("""
a able about above vary various vast vein via victory wage wagon wrap wrist web accept access account across act action add address after again against age ago agree air album all
alarm almost alone along already also always am among amount an and angry animal another answer any anyone anything app
apple are area arm around art as ask at audio away baby back bad bag balance ball balm band bank bar base basic bath be
beach bean bear beat beautiful because become bed been before begin behind believe bell below best better between big
bike bird birthday bit black blood blue boat body bolt book border born both bottle bottom bowl box boy bread break
breathe bridge bring brother brown budget build building burn bus business busy but buy by cabin cable cafe cake call
calm camera can cancel car card care carry case cat catch cause center chain chair chance change channel chapter chat
cheap check cheese child children choose church city class clean clear click climb clock close cloth cloud club coach
coat code coffee cold college color come comedy comfort common company computer contact control cook cool copy corner
correct cost could count country course court cover cream create cross crowd cry cup current curry cut dad daily dance
dark data date daughter day dead deal dear death december decide deep degree delete delhi dentist design desk detail
device diet dinner dirty discover dish do doctor document dog dollar door dot double down download dragon drama dream
dress drink drive driver drop drum dry due during dust each ear early earth east easy eat edge edit egg eight either
email empty end energy engine english enjoy enough enter error even evening ever every exam example excel exit expect
explain eye face fact fail fair fall family fan far farm fast fat father favorite fear feed feel feet few field fight
file fill film final find fine finger finish fire first fish fit five fix flat flight floor flower fly focus folder
follow food foot football for force forget form forward found four free fresh friday friend from front fruit full fun
funny future gallery game garden gas gate general get gift girl give glass go goal goat gold golf good google got
grade gray great green ground group grow guess guest guide guitar gun gym hair half hall hand handle happen happy hard
harm harmony has hat hate have he head health hear heart heat heaven heavy hello help her here hero hi high hill him
his hit hold hole holiday home hope horse hospital hot hotel hour house how huge human hundred hungry hurt i ice idea
if image important in india indian inside install instead internet into iron is island issue it item its jacket jail
jam january java jazz job join joke joy juice july jump june jungle just keep key keyboard kick kid kill kind king
kiss kitchen knee knife know lab ladder lady lake lamp land language laptop large last late later laugh law lazy lead
leaf learn least leather leave left leg lemon less lesson let letter level library lie life light like limit line lion
lip list listen little live load loan local lock log logic long look lord lose lot loud love lover low luck lunch machine
magic mail main make man manage mango many map march mark market match matter may maybe me meal mean meat media meet
meeting member memory men menu mercy message metal middle might mile milk million mind mine minute mirror miss mobile
model moment money monday monkey month moon more morning most mother motor mountain mouse mouth move movie much music
must my name narrow nation nature near neck need neighbor never new news next nice night nine no noise none noon
normal north nose not note nothing notice november now number nurse object ocean october of off offer office often oh
oil old on once one onion only open option or orange order other our out outside over own pack page pain paint pair pan
panel paper parent park part partner party pass past path pause pay peace pen people pepper perfect person pet phone
photo piano pick picture piece pilot pin pink pizza place plan plane plant plastic plate play player please plug pocket
poem point police pool poor pop popular post pot pour power practice pray present press pretty price prince print
prison private problem process product profile program project promise proper protect public pull pump puppy purple
push put quality queen question quick quiet quit quite race radio rain rainbow raise ran range rate rather reach read
ready real reason recipe record red relax remember remind remove rent repeat reply report rest result return rice rich
ride right ring rise river road robot rock room root rope rose rough round row royal rule run sad safe sail salad sale
salt same sample sand sat saturday save say scene school science screen sea search season seat second secret see seed
seem self sell send senior sense september serious serve service set settings seven several shade shadow shake shall
shape share sharp she sheep sheet shine ship shirt shoe shoot shop short should shoulder shout show shower sick side
sign silent silly silver similar simple since sing singer single sir sister sit site six size skill skin skip sky
sleep slow small smart smell smile smoke snow so soap social sock soft softly software solar some someone something
son song soon sorry sort soul sound soup south space speak special speed spell spend spoon sport spot spring square
stage stand star start state station stay steal step still stomach stone stop store storm story strange street strong
student study style subject such sugar summer sun sunday sunny sunrise sunset support sure surprise sweet swim system
table take talk tall target task taste tax taxi tea teach teacher team tear tell ten tennis test text than thank that
the their them then there these they thick thin thing think third this those though thousand three throat through
throw thunder thursday ticket tie tiger tight till time tiny tip tired title to today toe together tomorrow tone
tonight too tool tooth top total touch tour toward town toy track trade traffic train travel tree trip trouble truck
true trust try tuesday tune turn tv twelve twenty two type ugly umbrella uncle under understand unit until up update
upload upon use useful user usual vacation valley value van vegetable very video view village visit voice volume vote
wait wake walk wall want war warm wash waste watch water wave way we weak wear weather web website wedding wednesday
week weekend weight welcome well west wet what wheel when where which while white who whole why wide wife wild will
win wind window wine wing winter wire wise wish with without wolf woman wonder wood word work world worry worse worst
would write writer wrong yard year yellow yes yesterday yet yoga you young your zero zone zoo
guru divine shubh insane excuses elevated wavy vibe proper admirin husn gul coke studio illuminati soulmate lovely
cabin cobra cobble capital rabbit carol coral color ballad salad salary gallery galaxy celery sultan sari saree curry
kebab kabab karma mantra avatar guru pundit jungle pyjama bungalow tandoori masala chai lassi dosa idli samosa paneer
biryani sunny honey badger bashing parental preach pretend priced brave break brick remain roman rahman ronin
jubilee darshan arm army armor armani dealt digital digest diligent dilute dungeon dosage dosing
meaning means movement moments natural nautical pacific pattern papaya paper puppet rafter raptor rapper rather ritual
rivers nuclear nucleus hardly harder hairy hurry cherry chariot chant chance channel china chianti kale kernel colonel
bonsai benign penny dyer dial denial suspect suite sit sid city sri shrimp serious siren sirius syrian
easy eastern ranger gerund gangster gallop gallon gallons golden gully glowing glory golmaal drishti stray street tree
satin saturn saturated casino cassava custard kasoor cashew cousin cushion
bars berries classy contra elevate elevator eliminate excuse gotten haven hire king kings lever liver loved lower makes
malaria manually mature nuclei parish rover said scandal sealing seal shad shed sole solo varies kung strange strong stray
american danish hawaiian harrison hourly holly halal ladle landscape lungs lunge lounge lottery loot
""".split())


# ---------------------------------------------------------------- how a name sounds
_KEY_SUBS = [(re.compile(p), r) for p, r in [
    (r"[^a-z0-9]+", ""), (r"ph", "f"), (r"ck", "k"), (r"chh?", "C"), (r"ssh|shh|sh", "s"), (r"th", "t"), (r"dh", "d"),
    (r"bh", "b"), (r"kh", "k"), (r"gh", "g"), (r"jh", "j"), (r"rh", "r"), (r"vh", "v"), (r"w", "v"), (r"z", "j"),
    (r"q", "k"), (r"x", "ks"), (r"c(?=[eiy])", "s"), (r"c", "k"), (r"C", "c"), (r"a+", "a"), (r"ee|ea|ie", "i"),
    (r"oo|ou", "u"), (r"ai|ay|ei|ey", "e"), (r"au|aw", "o"),
    (r"y$", "i"), (r"iy(?=[aeiou])", "y"), (r"(?<=[aeiou])h(?![aeiou])", ""), (r"(?<=[b-df-hj-np-tv-z])h", ""),
    (r"(.)\1+", r"\1")]]


@functools.lru_cache(maxsize=4096)
def sound(word: str) -> str:
    """A word as it sounds, spelled one way: "Dosanjh" and "Doshanj" are both "dosanj"."""
    s = word[:MAX_WORD].lower()
    for pat, r in _KEY_SUBS:
        s = pat.sub(r, s)
    return s


_VOWELS = set("aeiouy")
# How easily one sound is heard as another (0 = the same, 1 = unlikely).
_NEAR = {frozenset(p): c for p, c in {
    ("l", "r"): 0.5, ("d", "t"): 0.4, ("v", "b"): 0.5, ("n", "m"): 0.5, ("j", "s"): 0.6, ("g", "k"): 0.4, ("j", "g"): 0.5,
    ("p", "b"): 0.5, ("p", "f"): 0.4, ("d", "r"): 0.5, ("c", "j"): 0.5, ("c", "s"): 0.5, ("j", "d"): 0.7, ("f", "v"): 0.6,
}.items()}


def _sub(a: str, b: str) -> float:
    if a == b:
        return 0.0
    if a in _VOWELS and b in _VOWELS:
        return 0.35
    return _NEAR.get(frozenset((a, b)), 1.0)


_SUB_ROWS = {x: {y: _sub(x, y) for y in "abcdefghijklmnopqrstuvwxyz0123456789"} for x in "abcdefghijklmnopqrstuvwxyz0123456789"}


@functools.lru_cache(maxsize=8192)
def _dist(a: str, b: str, limit: float = 99.0) -> float:
    """How far apart two sounds are. Anything over limit may come back as any number over it."""
    gaps = [0.4 if ch in _VOWELS else 0.9 for ch in b]
    prev = [0.0]
    for g in gaps:
        prev.append(prev[-1] + g)
    for x in a:
        cx = 0.4 if x in _VOWELS else 0.9
        subs = _SUB_ROWS[x]
        left = prev[0] + cx
        row = [left]
        low = left
        for j, y in enumerate(b):
            best = prev[j] + subs[y]
            up = prev[j + 1] + cx
            if up < best:
                best = up
            left += gaps[j]
            if best < left:
                left = best
            row.append(left)
            if left < low:
                low = left
        if low > limit:
            return low  # it only grows from here
        prev = row
    return prev[-1]


def alike(a: str, b: str) -> float:
    """How alike two words sound, 0 to 1."""
    ka, kb = sound(a), sound(b)
    if not ka or not kb:
        return 0.0
    return max(0.0, 1.0 - _dist(ka, kb) / max(len(ka), len(kb)))


# ---------------------------------------------------------------- the index
class _Entry:
    __slots__ = ("name", "words", "keys", "joined", "length", "kind")

    def __init__(self, name: str, kind: str) -> None:
        self.name, self.kind = name, kind
        self.words = re.findall(r"[\w$'’]+", name)
        self.keys = tuple(sound(w) for w in self.words)
        self.joined = "".join(self.keys)
        self.length = len(self.joined)


_CLASS = {"b": "b", "p": "b", "f": "b", "v": "b", "d": "d", "t": "d", "g": "g", "k": "g", "j": "j", "c": "j", "s": "j",
          "l": "l", "r": "l", "n": "n", "m": "n"}


def _class(key: str) -> str:
    """The rough first sound, so a lookup compares only names that could match."""
    return _CLASS.get(key[:1], "_")


def _single_ok(e: _Entry) -> bool:
    """A one-word name a near match may become: not an ordinary word ("King", "Lover") and not too short."""
    return len(e.keys) > 1 or (e.kind in ("song", "artist", "city", "user") and e.name.lower() not in COMMON
                               and (e.length >= 5 or e.kind == "user") and e.name not in ("King", "Thaman", "Lover"))


def _index(entries: list[_Entry]) -> dict[tuple[int, str], list[_Entry]]:
    out: dict[tuple[int, str], list[_Entry]] = {}
    for e in entries:
        if e.keys and e.keys[0] and _single_ok(e):
            out.setdefault((len(e.keys), _class(e.keys[0])), []).append(e)
    return out


def _spell(items: list[str], kind: str) -> list[_Entry]:
    return [_Entry(x, kind) for x in items]


_ARTIST_INDEX = _index(_spell(ARTISTS, "artist"))
_PEOPLE_INDEX = _index(_spell([*ARTISTS, *ACTORS], "artist"))
_MUSIC_INDEX = _index([*_spell(SONGS, "song"), *_spell(ARTISTS, "artist"), *_spell(FILMS, "film"), *_spell(ACTORS, "artist")])
_CITY_INDEX = _index(_spell(CITIES, "city"))
_LISTED = {n.lower() for n in [*ARTISTS, *ACTORS, *SONGS, *FILMS, *APPS, *CITIES, *FIRST_NAMES, *LAST_NAMES]}
_LISTED_WORDS = {w.lower() for n in [*ARTISTS, *ACTORS, *FILMS, *CITIES, *FIRST_NAMES, *LAST_NAMES]
                 for w in re.findall(r"\w+", n)} - COMMON
# One-word songs by how they sound: an ordinary word said alone where a song belongs is that song ("here" is Heer).
_SAME_SOUND_SONG: dict[str, str] = {}
for _s in SONGS:
    if len(re.findall(r"\w+", _s)) == 1:
        _SAME_SOUND_SONG.setdefault(sound(_s), _s)
_ARTIST_KEYS = {" ".join(sound(w) for w in re.findall(r"[\w$]+", n)) for n in ARTISTS}
_MUSIC_KEYS = _ARTIST_KEYS | {" ".join(sound(w) for w in re.findall(r"\w+", n)) for n in SONGS}


# Names people have, word by word: one of them is never rewritten into another.
_FIRST_WORDS = {n.lower() for n in FIRST_NAMES if " " not in n}
_FIRSTS = _FIRST_WORDS | {n.split()[0].lower() for n in [*ARTISTS, *ACTORS] if " " in n} - COMMON
_LASTS = {n.lower() for n in LAST_NAMES} | {n.split()[-1].lower() for n in [*ARTISTS, *ACTORS] if " " in n} - COMMON


def is_first_name(word: str) -> bool:
    """A first name we know, spelled just so."""
    return word.lower() in _FIRST_WORDS


# Words said after "my name is" or "mera naam" that describe the name, or anything else, and are no name.
_NOT_NAMES = frozenset("""
kharab kharaab accha acha achha acchha bura buri sundar sunder badhiya mast lamba lambi chhota chota chhoti choti bada badi
mushkil aasan asaan galat sahi theek thik alag naya naye purana purani pyara pyaari ajeeb bekar bekaar ganda gandi bhool
bhul likha likho likhna likhi bola bolo bolna bolta pata maloom kuch kuchh koi kaisa kaise kaisi kahan kab kyun kyu kaun kya
nahi nahin nahee haan ha mera meri mere tera teri tere apna apni uska unka hamara tumhara aapka iska isliye lekin magar agar
par pe mein main hum tum aap tu wo woh vo ye yeh yahi wahi sab sabko bahut bohot thoda zyada jyada kam bilkul sirf bas abhi
kal aaj parso phir fir gaya gayi gaye raha rahi rahe hua hui hue tha thi the hoga hogi hota hoti hain hai ho hoon hun karo
karna kiya diya liya rakha rakho badla badlo badal sun suno suna sunna chala chalo jao aao khatam band gum khali khaas
mashhoor mashoor famous popular unique boring awful terrible horrible stupid silly ugly pretty unusual confidential private
secret irrelevant unimportant important difficult easy hard tricky complicated common rare short lengthy mispronounced
misspelled misspelt mentioned written pronounced spelled printed listed missing blank empty attached included removed changed
taken used everywhere somewhere nowhere anywhere later soon already probably actually basically obviously really maybe perhaps
literally bad mud trouble danger legend history synonymous associated linked related similar different mispelled incorrect
correct right fine okay great awesome cool yahan wahan yaha waha idhar udhar upar neeche niche andar bahar saath matlab samajh samjha
weird odd ancient holy sacred unlucky cursed fake made decided finalised finalized done registered hidden known unheard foreign
hindu muslim sanskrit urdu french cute legendary iconic viral rubbish nonsense kinda
lena dena lene dene mana manaa jaana jana aana kehna kehte kaha bulao bulana pukaro chahiye chahta chahti rakho rakhna sad angry sorry afraid unknown anonymous nobody somebody anybody everyone none
""".split())
_NOT_NAME_END = re.compile(r"(?:ing|ful|less|ous|able|ible|tion|ness|ment|ward|wards)$", re.I)


# How a Hindi verb ends: "likhwana", "aata", "leta". (Sunita and Kavita are on the list.)
_VERB_END = re.compile(r"(?:n[ae]|t[aei])$")


def verb_like(word: str) -> bool:
    """A Hindi verb rather than a name, in "mera naam ... hai": written small, and no name we know."""
    return word.islower() and bool(_VERB_END.search(word)) and word not in _FIRST_WORDS and word not in _LASTS


def known_name(text: str) -> bool:
    """Every word is a name on the lists."""
    words = text.lower().split()
    return bool(words) and all(w in _FIRST_WORDS or w in _LASTS or w in _LISTED_WORDS for w in words)


def name_like(word: str) -> bool:
    """A word that can be part of a person's name: a name we know, or not an ordinary word."""
    w = word.lower().strip(".'’-")
    if w in _FIRST_WORDS or w in _LASTS:
        return True
    if not re.fullmatch(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", w) or len(w) > 20:
        return False
    if w in COMMON or w in _GLUE or w in _NOT_NAMES or _NOT_NAME_END.search(w):
        return False
    # Roman letters need a vowel, and no name has six consonants in a row.
    return not w.isascii() or (bool(re.search(r"[aeiouy]", w)) and not re.search(r"[b-df-hj-np-tv-xz]{6}", w))


# ---------------------------------------------------------------- the user's own names
def user_names() -> list[str]:
    """The names the user taught, oldest first."""
    try:
        got = db.get_setting("voice.names") or []
        return [str(x) for x in got if isinstance(x, str) and x.strip()]
    except Exception:
        return []


def _fact_names() -> list[str]:
    """Names in remembered facts: capitalised words that aren't ordinary English ("my sister is Dhvani")."""
    try:
        facts = db.get_setting("memory.facts") or []
    except Exception:
        return []
    out: list[str] = []
    for f in reversed([x for x in facts if isinstance(x, str)]):
        for i, w in enumerate(re.findall(r"[A-Za-z][A-Za-z'’]+", f)):
            if w[0].isupper() and len(w) > 2 and w.lower() not in COMMON and not (i == 0 and w.lower().startswith("user")):
                out.append(w)
    return out


def hint_words(limit: int = 60) -> list[str]:
    """The best words to bias speech to text with: the user's own names first, then names in their
    memories, then popular singers, songs, apps and cities."""
    try:
        pool = [*reversed(user_names()), *_fact_names()]
        rest = [ARTISTS[:26], APPS[:10], SONGS[:22], ACTORS[:12], FIRST_NAMES[:0], CITIES[:8]]
        for group in rest:
            pool += group
        pool += [*ARTISTS[26:], *SONGS[22:], *CITIES[8:], *LAST_NAMES]
        seen: set[str] = set()
        out: list[str] = []
        for w in pool:
            if len(out) >= max(0, limit):
                break
            if w.lower() not in seen:
                seen.add(w.lower())
                out.append(w)
        return out
    except Exception:
        log.debug("hint words failed", exc_info=True)
        return []


def is_artist(text: str) -> bool:
    """True for a singer or band we know, however it is spelled."""
    return _known(text, _ARTIST_KEYS)


def is_music(text: str) -> bool:
    """True when the whole text is a song or singer we know, however it is spelled."""
    return _known(text, _MUSIC_KEYS)


def is_listed(text: str) -> bool:
    """A singer, actor, song, film, app, city or name on the lists above, spelled right."""
    return text.strip().lower() in _LISTED


def _known(text: str, keys: set[str]) -> bool:
    try:
        if len(text) > MAX_TEXT:
            return False
        q = " ".join(text.split()).strip(" .,!?")
        if not q or q.lower() in COMMON:
            return False
        return " ".join(sound(w) for w in re.findall(r"[\w$]+", q)) in keys or \
            " ".join(sound(w) for w in re.findall(r"[\w$]+", correct(q, slot="music"))) in keys
    except Exception:
        return False


# ---------------------------------------------------------------- fixing misheard names
_WORD = re.compile(r"[A-Za-z][A-Za-z'’$]*")
# Function words of Hindi and English: never part of a name on their own.
_GLUE = frozenset("ki ka ke ko se me mein main hai ho na to do di da de aur ya is us ek hi tu tum mera meri mere teri tera "
                  "tere dil the of and by from with on in at for a an to my song gaana gana music video album playlist live "
                  "remix version cover lofi slowed reverb official lyrics lyrical acoustic unplugged mashup full".split())


def _ok_word(w: str) -> bool:
    return w.lower() not in COMMON and w.lower() not in _GLUE


# With a surname spelled right, how far the rest of the name may sound from the listed one's. "Janki Kapoor" is
# somebody, not a misheard "Janhvi Kapoor" (0.2). Played, a singer is meant: "Devjit Dosanjh" is Diljit (0.23).
NAME_OFF, NAME_OFF_MUSIC = 0.12, 0.25


def _someone_else(words: list[str], e: _Entry, off: float) -> bool:
    """True when the words name another person: "Rohan Sharma" is not a misheard "Rohit Sharma"."""
    if e.kind not in ("artist", "user") or len(e.keys) < 2:
        return False
    first, last = words[0].lower(), words[-1].lower()
    if first in _FIRSTS:
        key = sound(first)
        # Split in pieces ("Raj Kumar Rao"), a first name may be only the start of one.
        if key != e.keys[0] and (len(words) == len(e.keys) or not e.joined.startswith(key)):
            return True
    if len(words) < 2 or last not in _LASTS:
        return False
    if sound(last) != e.keys[-1]:
        return len(words) == len(e.keys)
    said, theirs = "".join(sound(w) for w in words[:-1]), "".join(e.keys[:-1])
    return _dist(said, theirs) > off * max(len(said), len(theirs))


def _match(words: list[str], index: dict[tuple[int, str], list[_Entry]], single_max: float, multi_max: float,
           each_max: float, single_ok: bool, off: float = NAME_OFF) -> tuple[str, float] | None:
    n = len(words)
    if n == 1 and (not single_ok or not _ok_word(words[0]) or len(words[0]) < 4):
        return None
    if not any(_ok_word(w) for w in words):
        return None
    keys = [sound(w) for w in words]
    if not all(keys):
        return None
    total_len = sum(len(k) for k in keys)
    best: tuple[str, float] | None = None
    if n > 1 or len(words[0]) >= 7:  # a name split or run together: "Dil jeet Dosanjh", "Sidhu Musewala", "Enuvjain"
        joined = "".join(keys)
        for count in (n - 1, n + 1):
            for e in index.get((count, _class(keys[0])), ()):
                if e.length >= 7 and abs(e.length - total_len) <= 2 and (len(e.keys) > 1 or n == 2) \
                        and (n > 1 or e.kind != "song"):
                    longest = max(e.length, total_len)
                    score = _dist(joined, e.joined, 0.12 * longest) / longest
                    if score <= 0.11 and (best is None or score < best[1]) and not _someone_else(words, e, off):
                        best = (e.name, score)
    for e in index.get((n, _class(keys[0])), ()):
        if abs(e.length - total_len) > max(2, e.length // 3):
            continue
        total, ok = 0.0, True
        for k, ek, w in zip(keys, e.keys, words):
            # A word that is ordinary English needs to sound almost the same ("Sing" for "Singh").
            limit = (each_max if _ok_word(w) else min(each_max, 0.36)) * max(len(k), len(ek))
            # Every letter too many costs at least 0.4, so most names are out before the slow comparison.
            d = 0.4 * abs(len(k) - len(ek))
            if d <= limit:
                d = _dist(k, ek, limit)
            if d > limit:
                ok = False
                break
            total += d
        if not ok:
            continue
        score = total / max(e.length, total_len)
        if n == 1:
            if e.length < 4 or score > single_max:
                continue
        elif score > (multi_max if e.length >= 10 else min(multi_max, 0.13)):
            continue
        if (best is None or score < best[1]) and not _someone_else(words, e, off):
            best = (e.name, score)
    return best


def _taught(word: str, mine: dict) -> str | None:
    """The taught spelling of a name that sounds just the same: "Varun" is "Varoon" only for someone who said so."""
    key = sound(word)
    same = [e.name for e in mine.get((1, _class(key)), ()) if e.joined == key]
    return None if not same or word.lower() in (x.lower() for x in same) else same[-1]


def _fix_slot(text: str, kind: str, mine: dict) -> str:
    """One argument slot ("Huss Huss from Devjit Doshanj") with its misheard names fixed."""
    tokens = list(_WORD.finditer(text))[:12]
    off = NAME_OFF_MUSIC if kind == "music" else NAME_OFF
    out, pos, i = [], 0, 0
    while i < len(tokens):
        done = False
        for n in (4, 3, 2, 1):
            if i + n > len(tokens):
                continue
            span = tokens[i:i + n]
            # Only words with a plain space between them make one name.
            if any(text[a.end():b.start()].strip(" .") for a, b in zip(span, span[1:])):
                continue
            words = [t.group(0) for t in span]
            phrase = text[span[0].start():span[-1].end()]
            low = " ".join(words).lower()
            alone = n == len(tokens)
            if low in _LISTED:
                got: tuple[str, float] | None = (phrase, 0.0)  # already right
                taught = _taught(words[0], mine) if n == 1 and mine else None
                if taught:
                    got = (taught, 0.0)
            else:
                got = _match(words, mine, 0.2, 0.2, 0.34, True, off) if mine else None
                if got is None and kind == "music":
                    # A whole song title misheard; or one word of it, which must be nearly right.
                    song_words = " ".join(words)
                    got = _match(words, _MUSIC_INDEX, 0.12, 0.2, 0.46, alone, off) if n > 1 or alone else None
                    if got is None and n == 1 and words[0].lower() not in _LISTED_WORDS:
                        got = _match(words, _ARTIST_INDEX, 0.08, 0.0, 0.1, True)
                    if got is None and alone and n == 1:
                        # "play here on Spotify": no one asks for the word "here"; the song Heer sounds just like it.
                        # "here" is said as "hear" (its last e is silent): Whisper wrote both for the song Heer.
                        same = _SAME_SOUND_SONG.get(sound(words[0])) \
                            or _SAME_SOUND_SONG.get(sound(re.sub(r"(?<=[^aeiou]e)re$", "ar", words[0].lower())))
                        got = (same, 0.0) if same and len(words[0]) >= 3 else None
                    if got and got[0].lower() == song_words.lower():
                        got = (phrase, 0.0)
                elif got is None and n > 1:
                    got = _match(words, _PEOPLE_INDEX, 0.0, 0.17, 0.36, False)
                elif got is None and kind == "search" and words[0].lower() not in _LISTED_WORDS and len(words[0]) > 5:
                    got = _match(words, _CITY_INDEX, 0.06, 0.0, 0.1, True)
            if got:
                new = got[0]
                if new != phrase and " ".join(re.findall(r"\w+", new)).lower() != " ".join(re.findall(r"\w+", phrase)).lower():
                    out.append(text[pos:span[0].start()] + new)
                    pos = span[-1].end()
                i += n
                done = True
                break
        if not done:
            i += 1
    return "".join(out) + text[pos:]


# Where a name is expected in a sentence, and which kind.
_SLOTS = [
    (re.compile(r"\b(?:play|put on|listen to|bajao|song|songs|singer|artist|album|gaana|gana|gaane)\s+(?P<s>.+)", re.I), "music"),
    (re.compile(r"\b(?:by|from)\s+(?P<s>(?!the\b|my\b|a\b).+)", re.I), "person"),
    (re.compile(r"\b(?:search(?: for)?|look up|google|find|about|who is|who's|movies? of|film)\s+(?P<s>.+)", re.I), "search"),
    (re.compile(r"\b(?:call|message|text|email|mail|whatsapp|contact|ping|tell|ask)\s+(?P<s>.+)", re.I), "person"),
]
_SLOT_END = re.compile(r"\s+(?:(?:on|in|using|inside) (?:the )?(?:spotify|youtube|google|chrome|amazon|whatsapp)|and then|then)\b.*", re.I)
_HINDI_SLOT = re.compile(r"^(?P<s>.+?)\s+(?:(?:ka|ke|ki|wala)\s+)?(?:gaana|gana|gaane|gane|song)\b", re.I)


def _mine(user: tuple[str, ...]) -> dict[tuple[int, str], list[_Entry]]:
    return _index(_spell(list(user), "user"))


_mine_cached = functools.lru_cache(maxsize=8)(_mine)


@functools.lru_cache(maxsize=512)
def _correct(text: str, slot: str | None, user: tuple[str, ...]) -> str:
    mine = _mine_cached(user)
    if slot:
        return _fix_slot(text, slot, mine)
    if not any(p.search(text) for p, _ in _SLOTS) and not _HINDI_SLOT.search(text):
        return text
    out = text
    m = _HINDI_SLOT.match(out)
    if m and not re.match(r"(?:play|search|open|put|look|find|google)\b", out, re.I):
        out = _fix_slot(m.group("s"), "music", mine) + out[m.end("s"):]
    covered: int | None = None  # where a music slot began: it takes in any "by ..." after it
    for pat, kind in _SLOTS:
        m = pat.search(out)
        if not m or (covered is not None and m.start("s") >= covered):
            continue
        if kind == "music":
            covered = m.start("s")
        body = m.group("s")
        end = _SLOT_END.search(body)
        cut = end.start() if end else len(body)
        fixed = _fix_slot(body[:cut], kind, mine)
        if fixed != body[:cut]:
            out = out[:m.start("s")] + fixed + body[cut:]
    return out


def correct(text: str, slot: str | None = None) -> str:
    """The text with misheard names fixed, when it is clear which name was meant.

    Without slot, only the parts of a sentence where a name belongs are looked at ("play ...", "by ...",
    "search ...", "call ..."). With slot ("music", "search" or "person") the whole text is such a part.
    Never raises."""
    try:
        if not text or len(text) > MAX_TEXT:
            return text
        return _correct(text, slot, tuple(user_names()))
    except Exception:
        log.debug("name correction failed", exc_info=True)
        return text


# ---------------------------------------------------------------- teaching a name
def clean_name(name: str) -> str:
    """A name fit to keep: letters only, at most four words, or "" when it isn't one."""
    n = " ".join(re.sub(r"[^\w\s.'’-]", " ", name or "", flags=re.UNICODE).split()).strip(" .'’-")
    n = re.sub(r"[\d_]", "", n).strip()
    if not n or len(n) > 40 or len(n.split()) > 4 or len(n) < 2:
        return ""
    return " ".join(w[:1].upper() + w[1:] for w in n.split())


def renames(steps: list) -> str:
    """The name these steps would put in place of another that is saved, or "". (The same name with a surname
    added, or spelled another way, is no other name.)"""
    new = next((clean_name(str(a.get("name") or "")) for n, a in steps if n == "add_name" and a.get("mine")), "")
    if not new:
        return ""
    from . import memory

    for f in memory.facts():
        m = re.match(r"(?:my|the user'?s) name is (.+)", f, re.I)
        if m:
            a, b = ([sound(w) for w in x.split()] for x in (m.group(1), new))
            return "" if a[:len(b)] == b or b[:len(a)] == a else new
    return ""


@tool("add_name", "Teach Atlas a name or word it keeps mishearing, so speech to text listens for it.",
      {"name": {"type": "string", "description": "The name, spelled right"},
       "mine": {"type": "boolean", "description": "True when it is the user's own name"}}, ["name"],
      model_risk="confirm", basic=True, summary_fn=lambda a: f"Listen for the name:\n{a.get('name', '')}")
async def add_name(name: str, mine: bool = False) -> str:
    n = clean_name(name)
    if not n:
        raise ToolError("I didn't catch that as a name")
    keep = [x for x in user_names() if x.lower() != n.lower()]
    db.set_setting("voice.names", [*keep, n][-MAX_NAMES:])
    if mine:
        from . import memory

        others = [f for f in memory.facts() if not re.match(r"(?:my|the user'?s) name is\b", f, re.I)]
        db.set_setting("memory.facts", [*others, f"My name is {n}"][-memory.MAX_FACTS:])
    payload: dict[str, Any] = {"settings": db.all_settings()}
    await bus.emit("settings.changed", payload)
    return f"Nice to meet you, {n}" if mine else f"Got it, {n}"
